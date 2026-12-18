"""Offline ingest of exported AI conversation histories with a redaction firewall.

Supported exports (auto-detected):

* ChatGPT ``conversations.json`` (``mapping`` tree)
* Claude.ai ``conversations.json`` (``chat_messages``) or Markdown transcripts
* Claude Code local transcripts (``*.jsonl`` with ``type`` user/assistant + ``message``)
* OpenAI Codex CLI transcripts (``*.jsonl`` rollout events / message items)

Before anything is stored, local OS user paths, e-mail addresses, bearer
tokens, common API-key shapes and user-configured keywords are redacted.
Only the redacted, normalised messages are written to
``<root>/.vault-state/chats.jsonl``. Nothing is sent anywhere.
"""

import hashlib
import json
import os
import re

from . import catalogue as cat
from .errors import VaultError

PATH_PATTERNS = [
    re.compile(r"/(?:Users|home)/[^/\s\"'<>]+(?:/[^\s\"'<>]*)?"),
    re.compile(r"[A-Za-z]:\\(?:Users|Documents and Settings)\\[^\\\s\"'<>]+(?:\\[^\s\"'<>]*)?", re.IGNORECASE),
]
EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w-])")
SECRET_PATTERNS = [
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
]


def redact(text, keywords=()):
    """Return (redacted_text, counts)."""
    counts = {"path": 0, "email": 0, "secret": 0, "keyword": 0}
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    for pattern in SECRET_PATTERNS:
        text, n = pattern.subn("[REDACTED_SECRET]", text)
        counts["secret"] += n
    for pattern in PATH_PATTERNS:
        text, n = pattern.subn("[REDACTED_PATH]", text)
        counts["path"] += n
    text, n = EMAIL_RE.subn("[REDACTED_EMAIL]", text)
    counts["email"] += n
    for keyword in keywords:
        if keyword and keyword.strip():
            text, n = re.subn(re.escape(keyword.strip()), "[REDACTED_KEYWORD]", text, flags=re.IGNORECASE)
            counts["keyword"] += n
    return text, counts


# --------------------------------------------------------------------------- format parsers

def _content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if "parts" in content:
            return "\n".join(_content_text(p) for p in content["parts"])
        if "text" in content:
            return _content_text(content["text"])
        return ""
    if isinstance(content, list):
        out = []
        for item in content:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                kind = item.get("type", "")
                if kind in ("text", "input_text", "output_text", "") and "text" in item:
                    out.append(_content_text(item["text"]))
        return "\n".join(x for x in out if x)
    return ""


def _parse_chatgpt(data):
    sessions = []
    for conv in data:
        mapping = conv.get("mapping") or {}
        node_id = conv.get("current_node")
        chain = []
        seen = set()
        while node_id and node_id in mapping and node_id not in seen:
            seen.add(node_id)
            chain.append(mapping[node_id])
            node_id = mapping[node_id].get("parent")
        nodes = list(reversed(chain)) if chain else sorted(
            mapping.values(), key=lambda n: ((n.get("message") or {}).get("create_time") or 0))
        messages, model = [], None
        for node in nodes:
            msg = node.get("message")
            if not msg:
                continue
            role = (msg.get("author") or {}).get("role", "")
            if role not in ("user", "assistant"):
                continue
            text = _content_text(msg.get("content") or {})
            if text.strip():
                messages.append({"role": role, "text": text})
            slug = (msg.get("metadata") or {}).get("model_slug")
            if slug and role == "assistant":
                model = slug
        sessions.append({"format": "chatgpt", "model": "chatgpt", "model_detail": model or "",
                         "external_id": str(conv.get("id") or conv.get("conversation_id") or conv.get("title") or ""),
                         "messages": messages})
    return sessions


def _parse_claude_ai(data):
    sessions = []
    for conv in data:
        messages = []
        for msg in conv.get("chat_messages") or []:
            sender = msg.get("sender", "")
            role = "assistant" if sender == "assistant" else "user" if sender == "human" else ""
            if not role:
                continue
            text = msg.get("text") or _content_text(msg.get("content") or [])
            if text.strip():
                messages.append({"role": role, "text": text})
        sessions.append({"format": "claude_ai", "model": "claude", "model_detail": "",
                         "external_id": str(conv.get("uuid") or conv.get("name") or ""), "messages": messages})
    return sessions


MD_ROLE = re.compile(r"^(?:#{1,4}\s*|\*\*)?(Human|User|You|Assistant|Claude)(?:\*\*)?\s*:?(?:\*\*)?\s*$|^\*\*(Human|User|Assistant|Claude):\*\*\s*(.*)$", re.IGNORECASE)


def _parse_claude_markdown(text):
    messages, role, buf = [], None, []

    def flush():
        if role and "\n".join(buf).strip():
            messages.append({"role": role, "text": "\n".join(buf).strip()})

    for line in text.splitlines():
        m = MD_ROLE.match(line.strip())
        if m:
            flush()
            name = (m.group(1) or m.group(2) or "").lower()
            role = "user" if name in ("human", "user", "you") else "assistant"
            buf = [m.group(3)] if m.group(3) else []
            continue
        buf.append(line)
    flush()
    return [{"format": "claude_markdown", "model": "claude", "model_detail": "", "external_id": "", "messages": messages}]


def _parse_jsonl(lines):
    objs = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            objs.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    is_claude_code = any(isinstance(o, dict) and o.get("type") in ("user", "assistant") and isinstance(o.get("message"), dict) for o in objs)
    is_codex = any(isinstance(o, dict) and ("payload" in o or o.get("type") in ("response_item", "session_meta", "message"))
                   for o in objs)
    messages = []
    if is_claude_code:
        sid, model = "", ""
        for o in objs:
            if not isinstance(o, dict) or o.get("type") not in ("user", "assistant"):
                continue
            msg = o.get("message") or {}
            role = msg.get("role") or o.get("type")
            content = msg.get("content")
            if isinstance(content, list) and all(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                continue
            text = _content_text(content)
            sid = sid or str(o.get("sessionId") or "")
            if role == "assistant" and msg.get("model"):
                model = msg["model"]
            if text.strip():
                messages.append({"role": role, "text": text})
        return [{"format": "claude_code", "model": "claude", "model_detail": model, "external_id": sid, "messages": messages}]
    if is_codex:
        sid, model = "", ""
        for o in objs:
            if not isinstance(o, dict):
                continue
            item = o.get("payload") if isinstance(o.get("payload"), dict) else o
            if o.get("type") == "session_meta":
                sid = str(item.get("id") or sid)
                continue
            if item.get("type") == "turn_context" or o.get("type") == "turn_context":
                model = item.get("model") or model
                continue
            if item.get("type") != "message":
                continue
            role = item.get("role")
            if role not in ("user", "assistant"):
                continue
            text = _content_text(item.get("content") or [])
            if text.strip():
                messages.append({"role": role, "text": text})
        return [{"format": "codex", "model": "codex", "model_detail": model, "external_id": sid, "messages": messages}]
    raise VaultError("unrecognised JSONL transcript (expected Claude Code or Codex CLI events)")


def parse_export(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as handle:
        raw = handle.read().decode("utf-8-sig", errors="replace")
    if ext == ".jsonl":
        return _parse_jsonl(raw.splitlines())
    if ext in (".md", ".markdown", ".txt"):
        return _parse_claude_markdown(raw)
    if ext == ".json":
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("conversations") or [data]
        if not isinstance(data, list) or not data:
            raise VaultError("empty or unrecognised conversation export")
        first = data[0]
        if isinstance(first, dict) and "mapping" in first:
            return _parse_chatgpt(data)
        if isinstance(first, dict) and "chat_messages" in first:
            return _parse_claude_ai(data)
        raise VaultError("unrecognised JSON export (expected ChatGPT mapping or Claude.ai chat_messages)")
    raise VaultError(f"unsupported transcript file type: {ext}")


# --------------------------------------------------------------------------- store

def chats_path(root):
    return os.path.join(cat.state_dir(root), "chats.jsonl")


def load_sessions(root):
    path = chats_path(root)
    out = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    out.append(json.loads(line))
    return out


def ingest(root, paths, keywords=(), model_override=None):
    if not os.path.isdir(cat.state_dir(root)):
        raise VaultError("vault not initialised (run: python3 -m evidence_vault init ROOT)")
    existing = {s["session_id"]: s for s in load_sessions(root)}
    summary = {"files": 0, "sessions": 0, "messages": 0, "redactions": {"path": 0, "email": 0, "secret": 0, "keyword": 0}}
    for path in paths:
        parsed = parse_export(path)
        summary["files"] += 1
        label = os.path.basename(path)
        for index, session in enumerate(parsed):
            messages = []
            for m_index, msg in enumerate(session["messages"]):
                text, counts = redact(msg["text"], keywords)
                for k, v in counts.items():
                    summary["redactions"][k] += v
                messages.append({"index": m_index, "role": msg["role"], "text": text})
            ext_id, _ = redact(session.get("external_id", ""), keywords)
            digest = hashlib.sha256(f"{label}|{index}|{ext_id}".encode("utf-8")).hexdigest()[:16]
            sid = f"{session['format']}-{digest}"
            model = model_override or session["model"]
            detail, _ = redact(session.get("model_detail", ""), keywords)
            existing[sid] = {"session_id": sid, "format": session["format"], "model": model, "model_detail": detail,
                             "source_label": redact(label, keywords)[0], "messages": messages}
            summary["sessions"] += 1
            summary["messages"] += len(messages)
    tmp = chats_path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        for session in existing.values():
            handle.write(json.dumps(session, ensure_ascii=False) + "\n")
    os.replace(tmp, chats_path(root))
    summary["sessions_stored_total"] = len(existing)
    summary["models"] = sorted({s["model"] for s in existing.values()})
    return summary
