"""Disposable SQLite index, search with per-hit re-verification, coverage footer,
issues log and audit.

Everything written here lives under ``<root>/.vault-state/``:
``vault.sqlite``, ``cache/``, ``index-report.json`` and ``issues.jsonl``.
Deleting ``.vault-state/`` loses nothing that cannot be rebuilt except the
issues log.
"""

import datetime as _dt
import json
import os
import sqlite3

from . import catalogue as cat
from .errors import IntegrityError, RestrictedError, VaultError
from .extractors import Extraction, extract_path, is_supported
from .ftsquery import matches_literal, parse_query, to_fts5
from .hashing import stream_sha256

SCHEMA_VERSION = 1


def _now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def db_path(root):
    return os.path.join(cat.state_dir(root), "vault.sqlite")


def report_path(root):
    return os.path.join(cat.state_dir(root), "index-report.json")


def issues_path(root):
    return os.path.join(cat.state_dir(root), "issues.jsonl")


def fts5_available():
    if os.environ.get("EVIDENCE_VAULT_DISABLE_FTS5") == "1":
        return False
    try:
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        conn.close()
        return True
    except sqlite3.OperationalError:
        return False


def _connect(root):
    os.makedirs(cat.state_dir(root), exist_ok=True)
    return sqlite3.connect(db_path(root))


# --------------------------------------------------------------------------- index

def build_index(root):
    """Rebuild the disposable index from catalogue.json.

    Every record's file is re-hashed first. Records with ``fulltext_allowed``
    other than ``true`` are stored as metadata only; no body text is read.
    """
    records = cat.load_catalogue(root)
    os.makedirs(os.path.join(cat.state_dir(root), "cache"), exist_ok=True)
    use_fts = fts5_available()
    tmp_db = db_path(root) + ".building"
    if os.path.exists(tmp_db):
        os.remove(tmp_db)
    conn = sqlite3.connect(tmp_db)
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE records (
            id TEXT PRIMARY KEY, lane TEXT, path TEXT, sha256 TEXT, bytes INTEGER,
            classification TEXT, source_status TEXT, fulltext_allowed INTEGER,
            status TEXT, error TEXT, passages INTEGER, warnings TEXT);
        CREATE TABLE passages (
            pid INTEGER PRIMARY KEY, record_id TEXT, seq INTEGER, locator TEXT,
            ref_type TEXT, text TEXT, links TEXT);
        """
    )
    if use_fts:
        conn.execute("CREATE VIRTUAL TABLE passages_fts USING fts5(text, content='passages', content_rowid='pid', tokenize='unicode61 remove_diacritics 2')")
    report = {"generated_at": _now(), "engine": "fts5" if use_fts else "literal-substring",
              "indexed": [], "metadata_only": [], "omitted": [], "warnings": {}}
    for record in records:
        status, error, extraction = "metadata_only", None, None
        try:
            full = cat.source_path(root, record)
            cat.verify_record(root, record)
            if record.fulltext_allowed is True:
                if not is_supported(full):
                    status, error = "omitted", "unsupported format"
                else:
                    extraction = _cached_extract(root, record, full)
                    if extraction.passages:
                        status = "indexed"
                    else:
                        # e.g. an image-only scan: counting it as searched would turn
                        # "zero hits" into a false statement of absence
                        status, error = "omitted", "no extractable text (image-only scan or empty file)"
        except IntegrityError as exc:
            status, error = "integrity_error", str(exc)
        except VaultError as exc:
            status, error = "extraction_error", str(exc)
        except Exception as exc:  # parser failures must not abort the whole index
            status, error = "extraction_error", f"{type(exc).__name__}: {exc}"
        count = 0
        warnings = extraction.warnings if extraction else []
        if extraction:
            for seq, passage in enumerate(extraction.passages):
                cur = conn.execute(
                    "INSERT INTO passages (record_id, seq, locator, ref_type, text, links) VALUES (?,?,?,?,?,?)",
                    (record.id, seq, passage.locator, passage.ref_type, passage.text, json.dumps(passage.links)),
                )
                if use_fts:
                    conn.execute("INSERT INTO passages_fts (rowid, text) VALUES (?, ?)", (cur.lastrowid, passage.text))
                count += 1
        conn.execute(
            "INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (record.id, record.lane, record.path, record.sha256, record.bytes, record.classification,
             record.source_status, 1 if record.fulltext_allowed is True else 0, status, error, count,
             json.dumps(warnings)),
        )
        if status == "indexed":
            report["indexed"].append(record.id)
        elif status == "metadata_only":
            report["metadata_only"].append(record.id)
        else:
            report["omitted"].append({"id": record.id, "status": status, "error": error})
        if warnings:
            report["warnings"][record.id] = warnings
    conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.execute("INSERT INTO meta VALUES ('engine', ?)", (report["engine"],))
    conn.execute("INSERT INTO meta VALUES ('built_at', ?)", (report["generated_at"],))
    conn.commit()
    conn.close()
    os.replace(tmp_db, db_path(root))
    with open(report_path(root), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    report["catalogued_total"] = len(records)
    return report


def _cached_extract(root, record, full):
    cache_file = os.path.join(cat.state_dir(root), "cache", f"{record.sha256}.json")
    if os.path.isfile(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as handle:
                return Extraction.from_dict(json.load(handle))
        except (ValueError, KeyError, TypeError):
            pass
    extraction = extract_path(full)
    tmp = cache_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(extraction.to_dict(), handle, ensure_ascii=False)
    os.replace(tmp, cache_file)
    return extraction


def _require_index(root):
    if not os.path.isfile(db_path(root)):
        raise VaultError("no index found (run: python3 -m evidence_vault index ROOT)")


# --------------------------------------------------------------------------- coverage footer

def coverage_footer(root):
    """Computed negative-coverage boundary for every search answer.

    Reports what was NOT searched, so that zero hits can never be read as
    "absent from the corpus".
    """
    _require_index(root)
    catalogued = cat.load_catalogue(root)
    conn = _connect(root)
    rows = {r[0]: r for r in conn.execute("SELECT id, status FROM records")}
    conn.close()
    report = {}
    if os.path.isfile(report_path(root)):
        with open(report_path(root), "r", encoding="utf-8") as handle:
            report = json.load(handle)
    indexed = [r.id for r in catalogued if rows.get(r.id, (None, None))[1] == "indexed"]
    metadata_only = [r.id for r in catalogued if rows.get(r.id, (None, None))[1] == "metadata_only"]
    omitted = sorted({o["id"] for o in report.get("omitted", [])} |
                     {r.id for r in catalogued if r.id not in rows})
    return {
        "catalogued_total": len(catalogued),
        "fulltext_indexed_count": len(indexed),
        "metadata_only_count": len(metadata_only),
        "metadata_only_ids": metadata_only,
        "omitted_or_errored_count": len(omitted),
        "omitted_ids": omitted,
        "note": ("Search covered only the fulltext-indexed records. Zero hits does not establish "
                 "absence: metadata-only and omitted/errored records were not searched."),
    }


def render_footer(footer):
    lines = [
        "-- coverage footer --",
        f"catalogued_total: {footer['catalogued_total']}",
        f"fulltext_indexed_count: {footer['fulltext_indexed_count']}",
        f"metadata_only_count: {footer['metadata_only_count']} {footer['metadata_only_ids']}",
        f"omitted_or_errored_count: {footer['omitted_or_errored_count']} {footer['omitted_ids']}",
        footer["note"],
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- search

def search(root, query, limit=20):
    """Search indexed passages. Every hit's source is re-verified (size + streaming
    SHA-256) before results are returned; any mismatch raises IntegrityError."""
    _require_index(root)
    groups = parse_query(query)
    footer = coverage_footer(root)
    records = cat.records_by_id(root)
    conn = _connect(root)
    engine = conn.execute("SELECT value FROM meta WHERE key='engine'").fetchone()[0]
    rows = []
    if groups:
        if engine == "fts5":
            expr = to_fts5(groups)
            try:
                rows = conn.execute(
                    "SELECT p.pid, p.record_id, p.locator, p.ref_type, p.text, p.links, bm25(passages_fts) "
                    "FROM passages_fts JOIN passages p ON p.pid = passages_fts.rowid "
                    "WHERE passages_fts MATCH ? ORDER BY bm25(passages_fts), p.pid LIMIT ?",
                    (expr, int(limit)),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                conn.close()
                raise VaultError(f"search query could not be run: {exc}") from exc
        else:
            for row in conn.execute("SELECT pid, record_id, locator, ref_type, text, links FROM passages ORDER BY pid"):
                if matches_literal(groups, row[4]):
                    rows.append(tuple(row) + (0.0,))
                    if len(rows) >= int(limit):
                        break
    conn.close()
    hits = []
    for pid, record_id, locator, ref_type, text, links, score in rows:
        record = records.get(record_id)
        if record is None:
            raise IntegrityError(f"{record_id}: indexed passage has no catalogue record (re-run index)")
        if not record.fulltext_allowed:
            raise IntegrityError(f"{record_id}: index holds text for a record that is not fulltext_allowed (re-run index)")
        # Re-hash the source for every hit (streaming, 64 KiB chunks): a file changed
        # after indexing can never be quoted from the stale index.
        digest = cat.verify_record(root, record)
        hits.append({
            "record_id": record_id, "path": record.path, "locator": locator, "ref_type": ref_type,
            "text": text, "links": json.loads(links), "sha256_verified": digest,
            "score": round(float(score), 6),
        })
    return {"query": query, "engine": engine, "hits": hits, "coverage_footer": footer}


def render_search(result):
    out = [f"query: {result['query']}  engine: {result['engine']}  hits: {len(result['hits'])}"]
    for hit in result["hits"]:
        snippet = hit["text"].replace("\n", " ")
        if len(snippet) > 240:
            snippet = snippet[:237] + "..."
        out.append(f"[{hit['record_id']}] {hit['path']} :: {hit['locator']}  (sha256 ok {hit['sha256_verified'][:12]})")
        out.append(f"    {snippet}")
        for link in hit["links"]:
            out.append(f"    link: {link}")
    out.append(render_footer(result["coverage_footer"]))
    return "\n".join(out)


# --------------------------------------------------------------------------- extract

def extract_record(root, record_id, locator=None, allow_restricted=False):
    records = cat.records_by_id(root)
    if record_id not in records:
        raise VaultError(f"unknown record id: {record_id}")
    record = records[record_id]
    sha = cat.verify_record(root, record)
    meta = {k: v for k, v in record.to_dict().items()}
    if not record.fulltext_allowed and not allow_restricted:
        raise RestrictedError(
            f"{record_id}: fulltext_allowed is false; body text is withheld (metadata only). "
            "The record exists and its SHA-256 verified."
        )
    extraction = extract_path(cat.source_path(root, record))
    passages = extraction.passages
    if locator:
        passages = [p for p in passages if p.locator == locator or p.locator.startswith(locator + " ")]
    return {"record": meta, "sha256_verified": sha, "passages": [p.to_dict() for p in passages],
            "warnings": extraction.warnings}


# --------------------------------------------------------------------------- issues

ISSUE_STATUSES = ("open", "confirmed", "resolved", "rejected")


def _read_issues(root):
    path = issues_path(root)
    events = []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    events.append(json.loads(line))
    return events


def _append_issue_event(root, event):
    os.makedirs(cat.state_dir(root), exist_ok=True)
    with open(issues_path(root), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def add_issue(root, record_id, note, kind="note", locator=None):
    records = cat.records_by_id(root)
    if record_id not in records:
        raise VaultError(f"unknown record id: {record_id}")
    if not isinstance(note, str) or not note.strip():
        raise VaultError("issue note must be non-empty")
    existing = [e for e in _read_issues(root) if e.get("event") == "add"]
    issue_id = f"I{len(existing) + 1}"
    event = {"event": "add", "issue_id": issue_id, "record_id": record_id, "kind": kind,
             "locator": locator, "note": note.strip(), "status": "open", "at": _now()}
    _append_issue_event(root, event)
    return event


def review_issue(root, issue_id, status, note=""):
    if status not in ISSUE_STATUSES:
        raise VaultError(f"status must be one of {ISSUE_STATUSES}")
    if not any(e.get("issue_id") == issue_id and e.get("event") == "add" for e in _read_issues(root)):
        raise VaultError(f"unknown issue id: {issue_id}")
    event = {"event": "review", "issue_id": issue_id, "status": status, "note": note, "at": _now()}
    _append_issue_event(root, event)
    return event


def list_issues(root, status=None):
    issues = {}
    for event in _read_issues(root):
        if event.get("event") == "add":
            issues[event["issue_id"]] = dict(event, history=[])
        elif event.get("event") == "review" and event.get("issue_id") in issues:
            issue = issues[event["issue_id"]]
            issue["history"].append({"status": event["status"], "note": event.get("note", ""), "at": event["at"]})
            issue["status"] = event["status"]
    out = list(issues.values())
    if status:
        out = [i for i in out if i["status"] == status]
    for issue in out:
        issue.pop("event", None)
    return out


# --------------------------------------------------------------------------- audit

def audit(root):
    """Re-verify every catalogued file and report index staleness."""
    records = cat.load_catalogue(root)
    rows = []
    for record in records:
        entry = {"id": record.id, "path": record.path}
        try:
            full = cat.source_path(root, record)
            if not os.path.isfile(full):
                entry["status"] = "missing"
            else:
                sha, size = stream_sha256(full)
                if size != record.bytes:
                    entry["status"] = "size_mismatch"
                elif sha != record.sha256:
                    entry["status"] = "sha256_mismatch"
                else:
                    entry["status"] = "ok"
        except VaultError as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)
        rows.append(entry)
    stale = []
    if os.path.isfile(db_path(root)):
        conn = _connect(root)
        indexed = {r[0]: r[1] for r in conn.execute("SELECT id, sha256 FROM records")}
        conn.close()
        for record in records:
            if indexed.get(record.id) != record.sha256:
                stale.append(record.id)
        index_state = "stale" if stale or set(indexed) - {r.id for r in records} else "current"
    else:
        index_state = "absent"
    ok = all(r["status"] == "ok" for r in rows)
    return {"ok": ok, "records": rows, "index_state": index_state, "stale_ids": stale,
            "counts": {s: sum(1 for r in rows if r["status"] == s) for s in sorted({r["status"] for r in rows})}}


def status(root):
    records = cat.load_catalogue(root)
    out = {"root": os.path.abspath(root), "catalogued_total": len(records), "fts5_available": fts5_available()}
    if os.path.isfile(db_path(root)):
        out["coverage_footer"] = coverage_footer(root)
        conn = _connect(root)
        out["engine"] = conn.execute("SELECT value FROM meta WHERE key='engine'").fetchone()[0]
        out["built_at"] = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()[0]
        out["passages"] = conn.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
        conn.close()
    else:
        out["index"] = "absent"
    out["open_issues"] = len(list_issues(root, "open"))
    return out


def indexed_passages(root, record_ids=None):
    """Yield (record_id, locator, ref_type, text, links) for fulltext-indexed records."""
    _require_index(root)
    conn = _connect(root)
    rows = conn.execute("SELECT record_id, locator, ref_type, text, links FROM passages ORDER BY pid").fetchall()
    conn.close()
    for record_id, locator, ref_type, text, links in rows:
        if record_ids is None or record_id in record_ids:
            yield record_id, locator, ref_type, text, json.loads(links)


def record_statuses(root):
    _require_index(root)
    conn = _connect(root)
    out = {r[0]: r[1] for r in conn.execute("SELECT id, status FROM records")}
    conn.close()
    return out
