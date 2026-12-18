"""Zero-dependency MCP server over stdio (JSON-RPC 2.0).

Accepts newline-delimited JSON (the MCP stdio transport) and, for older
clients, ``Content-Length`` framed messages; each reply uses the framing of
the request it answers. Implements ``initialize``,
``notifications/initialized``, ``ping``, ``tools/list`` and ``tools/call``.

Run: ``python3 -m evidence_vault mcp --root /path/to/vault``
"""

import json
import os
import sys
import traceback

from . import __version__
from . import catalogue as cat
from . import compare as cmp
from . import crossexam, prov, store
from .errors import RestrictedError, VaultError

PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

TOOLS = [
    {"name": "vault_status",
     "description": "Vault status and the computed negative-coverage footer (what is NOT searchable).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "vault_search",
     "description": ("Search fulltext-indexed passages. Each hit's source is re-verified by SHA-256 before it is returned. "
                     "Always read coverage_footer: zero hits never means absent from the corpus."),
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": 'Words, "exact phrase", OR, prefix*'},
         "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20}},
         "required": ["query"], "additionalProperties": False}},
    {"name": "vault_extract",
     "description": "Extract passages of one record with exact locators. Refused for records with fulltext_allowed false.",
     "inputSchema": {"type": "object", "properties": {
         "record_id": {"type": "string"}, "locator": {"type": "string"}},
         "required": ["record_id"], "additionalProperties": False}},
    {"name": "vault_compare",
     "description": "Zero-token drift comparison of two catalogued records (or files inside the vault root): URLs, numbers, dates, attribution verbs, EN/FR/RU negation flips.",
     "inputSchema": {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
                     "required": ["a", "b"], "additionalProperties": False}},
    {"name": "vault_verify_claims",
     "description": "Verify TextQuoteSelector anchors (count == 1) and the PROV-DM claim graph. Paths are relative to the vault root.",
     "inputSchema": {"type": "object", "properties": {
         "sources": {"type": "string"}, "edges": {"type": "string"}, "captures": {"type": "string"},
         "observed_only": {"type": "boolean", "default": False}},
         "required": ["sources", "edges"], "additionalProperties": False}},
    {"name": "vault_cross_examine",
     "description": "Cross-examine assertions from ingested sessions of 2+ models against primary vault passages. Model agreement is never evidence.",
     "inputSchema": {"type": "object", "properties": {"models": {"type": "array", "items": {"type": "string"}}},
                     "additionalProperties": False}},
    {"name": "vault_add_issue",
     "description": "Append an issue about a record to the vault's issues log (.vault-state/issues.jsonl). Never edits sources.",
     "inputSchema": {"type": "object", "properties": {
         "record_id": {"type": "string"}, "note": {"type": "string"},
         "kind": {"type": "string", "default": "note"}, "locator": {"type": "string"}},
         "required": ["record_id", "note"], "additionalProperties": False}},
]


class Server:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.initialized = False

    # -- helpers ------------------------------------------------------------
    def _inside(self, rel):
        return cat.resolve_inside(self.root, rel)

    def _side(self, spec):
        if spec in cat.records_by_id(self.root):
            return spec
        return self._inside(spec)

    def call_tool(self, name, args):
        args = args or {}
        if name == "vault_status":
            return store.status(self.root)
        if name == "vault_search":
            query = args.get("query")
            if not isinstance(query, str):
                raise VaultError("query must be a string")
            limit = int(args.get("limit", 20))
            return store.search(self.root, query, max(1, min(limit, 200)))
        if name == "vault_extract":
            return store.extract_record(self.root, args["record_id"], args.get("locator"), allow_restricted=False)
        if name == "vault_compare":
            return cmp.compare(self._side(args["a"]), self._side(args["b"]), root=self.root, allow_restricted=False)
        if name == "vault_verify_claims":
            captures = self._inside(args["captures"]) if args.get("captures") else None
            return prov.verify_claims(self._inside(args["sources"]), self._inside(args["edges"]),
                                      captures_dir=captures, vault_root=self.root,
                                      observed_only=bool(args.get("observed_only", False)))
        if name == "vault_cross_examine":
            return crossexam.cross_examine(self.root, models=args.get("models"))
        if name == "vault_add_issue":
            return store.add_issue(self.root, args["record_id"], args["note"], args.get("kind", "note"), args.get("locator"))
        raise KeyError(name)

    # -- JSON-RPC -----------------------------------------------------------
    def handle(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        method = msg["method"]
        mid = msg.get("id")
        is_notification = "id" not in msg
        params = msg.get("params") or {}
        if method == "notifications/initialized" or method.startswith("notifications/"):
            if method == "notifications/initialized":
                self.initialized = True
            return None
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return _result(mid, {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "local-evidence-vault", "version": __version__},
                "instructions": ("Local evidence vault. Read coverage_footer on every search; "
                                 "metadata-only records are never searched or extracted."),
            })
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": TOOLS})
        if method == "tools/call":
            name = params.get("name")
            if name not in {t["name"] for t in TOOLS}:
                return _error(mid, -32602, f"Unknown tool: {name}")
            try:
                payload = self.call_tool(name, params.get("arguments") or {})
                return _result(mid, {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                                     "isError": False})
            except RestrictedError as exc:
                return _result(mid, {"content": [{"type": "text", "text": f"RESTRICTED: {exc}"}], "isError": True})
            except (VaultError, KeyError, ValueError, TypeError, OSError) as exc:
                label = type(exc).__name__
                return _result(mid, {"content": [{"type": "text", "text": f"{label}: {exc}"}], "isError": True})
        if is_notification:
            return None
        return _error(mid, -32601, f"Method not found: {method}")


def _result(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _read_message(stream):
    """Return (raw_bytes, framed) or (None, None) at EOF."""
    while True:
        line = stream.readline()
        if not line:
            return None, None
        if not line.strip():
            continue
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1].strip())
            while True:
                header = stream.readline()
                if not header or header in (b"\r\n", b"\n"):
                    break
            return stream.read(length), True
        return line, False


def _write(stream, payload, framed):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framed:
        stream.write(b"Content-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data)
    else:
        stream.write(data + b"\n")
    stream.flush()


def serve(root, stdin=None, stdout=None):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer
    server = Server(root)
    while True:
        raw, framed = _read_message(stdin)
        if raw is None:
            return 0
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            _write(stdout, _error(None, -32700, "Parse error"), framed)
            continue
        try:
            if isinstance(msg, list):
                replies = [r for r in (server.handle(m) for m in msg) if r is not None]
                if replies:
                    _write(stdout, replies, framed)
                continue
            reply = server.handle(msg)
        except Exception as exc:  # never die on a bad request
            sys.stderr.write(traceback.format_exc())
            reply = _error(msg.get("id") if isinstance(msg, dict) else None, -32603, f"Internal error: {exc}")
        if reply is not None:
            _write(stdout, reply, framed)
