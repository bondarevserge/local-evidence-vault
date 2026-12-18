"""``verify-claims``: TextQuoteSelector anchoring plus a W3C PROV-DM claim graph check.

Inputs
------
sources (CSV or JSON): ``id``, ``path`` (relative to the captures folder) or
``record_id`` (a vault catalogue id), ``sha256`` (required with ``path``),
optional ``date``, ``url``.

claims_edges (CSV or JSON): ``edge_id``, ``subject``, ``relation``
(``wasDerivedFrom`` | ``wasAttributedTo`` | ``wasQuotedFrom``), ``object``,
``date``, ``prefix``, ``exact``, ``suffix``, ``speaker``, ``url``,
``observed``, ``does_not_establish``, ``counterexample``.

Every edge must state what it does NOT establish and a paired counterexample
(or an explicit "none found" statement). Model agreement, repetition and
outlet count are never treated as corroboration.
"""

import csv
import datetime as _dt
import io
import json
import os
import re

from . import catalogue as cat
from .errors import IntegrityError, VaultError
from .hashing import is_sha256_hex, verify_file
from .quote import SourceText, anchor
from .textnorm import url_hygiene

RELATIONS = ("wasDerivedFrom", "wasAttributedTo", "wasQuotedFrom")
DERIVATION = ("wasDerivedFrom", "wasQuotedFrom")
FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")
NUMERIC_RE = re.compile(r"^[-+]?\d+(?:[.,]\d+)?%?$")


def formula_risk(value):
    """True if a cell could be interpreted as a spreadsheet formula."""
    if not isinstance(value, str) or not value:
        return False
    if value[0] in FORMULA_LEAD and not NUMERIC_RE.match(value.strip()):
        return True
    return False


def safe_cell(value):
    """Neutralise formula-leading cells when writing CSV reports."""
    text = "" if value is None else str(value)
    return "'" + text if formula_risk(text) else text


def load_table(path):
    """Load CSV or JSON rows. Returns (rows, formula_findings)."""
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as handle:
        raw = handle.read().decode("utf-8-sig")
    if ext == ".json":
        data = json.loads(raw)
        rows = data.get("rows") if isinstance(data, dict) else data
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise VaultError(f"{os.path.basename(path)}: expected an array of objects or {{\"rows\": [...]}}")
        rows = [{k: ("" if v is None else v) for k, v in r.items()} for r in rows]
    else:
        rows = [dict(r) for r in csv.DictReader(io.StringIO(raw))]
    findings = []
    for index, row in enumerate(rows, start=2 if ext != ".json" else 1):
        for key, value in row.items():
            if isinstance(value, str) and formula_risk(value):
                findings.append({"file": os.path.basename(path), "row": index, "column": key})
    return rows, findings


def _s(row, key):
    value = row.get(key, "")
    return value.strip() if isinstance(value, str) else ("" if value is None else str(value))


def parse_when(value):
    """Parse an ISO date or timestamp. Returns (kind, value) with UTC normalisation."""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "date", _dt.date.fromisoformat(value)
    text = value.replace("Z", "+00:00")
    try:
        moment = _dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"not an ISO date or timestamp: {value!r}") from exc
    naive = moment.tzinfo is None
    if naive:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    return ("naive" if naive else "timestamp"), moment.astimezone(_dt.timezone.utc)


def not_before(later, earlier):
    """Same-day dates compare equal (>=); timestamps compare in UTC."""
    if later[0] == "date" or earlier[0] == "date":
        a = later[1] if later[0] == "date" else later[1].date()
        b = earlier[1] if earlier[0] == "date" else earlier[1].date()
        return a >= b
    return later[1] >= earlier[1]


def _truthy(value):
    return str(value).strip().lower() in ("1", "true", "yes", "y", "observed")


class _Issues:
    def __init__(self):
        self.items = []

    def add(self, severity, code, detail):
        self.items.append({"severity": severity, "code": code, "detail": detail})

    def errors(self):
        return [i for i in self.items if i["severity"] == "error"]


def verify_claims(sources_path, edges_path, captures_dir=None, vault_root=None, observed_only=False):
    sources_rows, src_formula = load_table(sources_path)
    edge_rows, edge_formula = load_table(edges_path)
    global_issues = _Issues()
    for f in src_formula + edge_formula:
        global_issues.add("error", "CSV_FORMULA_CELL", f"{f['file']} row {f['row']} column {f['column']!r} starts with a formula character")

    catalogue = cat.records_by_id(vault_root) if vault_root else {}
    sources = {}
    for row in sources_rows:
        sid = _s(row, "id")
        if not sid:
            global_issues.add("error", "SOURCE_NO_ID", "source row without id")
            continue
        if sid in sources:
            global_issues.add("error", "SOURCE_DUPLICATE_ID", sid)
            continue
        sources[sid] = row

    texts, integrity = {}, {}

    def load_source(sid):
        if sid in integrity:
            return integrity[sid]
        row = sources[sid]
        try:
            rec_id = _s(row, "record_id")
            if rec_id:
                if not vault_root:
                    raise VaultError("record_id given but no --vault root")
                if rec_id not in catalogue:
                    raise VaultError(f"record_id {rec_id} not in catalogue")
                record = catalogue[rec_id]
                cat.verify_record(vault_root, record)
                full = cat.source_path(vault_root, record)
            else:
                rel = _s(row, "path")
                sha = _s(row, "sha256").lower()
                if not rel:
                    raise VaultError("source has neither path nor record_id")
                if not is_sha256_hex(sha):
                    raise VaultError("source sha256 missing or malformed")
                base = captures_dir or os.path.dirname(os.path.abspath(sources_path))
                full = cat.resolve_inside(base, rel)
                expected_bytes = _s(row, "bytes")
                verify_file(full, sha, int(expected_bytes) if expected_bytes.isdigit() else None, label=sid)
            texts[sid] = SourceText.from_path(full)
            integrity[sid] = None
        except (IntegrityError, VaultError, OSError) as exc:
            integrity[sid] = str(exc)
        return integrity[sid]

    for sid, row in sources.items():
        url = _s(row, "url")
        if url:
            for problem in url_hygiene(url):
                global_issues.add("warning", "URL_HYGIENE", f"source {sid}: {problem}")

    results, graph, skipped = [], {}, []
    attributed, quoted_speakers = {}, {}
    for index, row in enumerate(edge_rows, start=1):
        eid = _s(row, "edge_id") or f"row{index}"
        if observed_only and not _truthy(row.get("observed", "")):
            skipped.append(eid)
            continue
        issues = _Issues()
        subject, relation, obj = _s(row, "subject"), _s(row, "relation"), _s(row, "object")
        if not subject or not obj:
            issues.add("error", "EDGE_INCOMPLETE", "subject and object are required")
        if relation not in RELATIONS:
            issues.add("error", "BAD_RELATION", f"{relation!r} is not one of {', '.join(RELATIONS)}")
        if not _s(row, "does_not_establish"):
            issues.add("error", "MISSING_DOES_NOT_ESTABLISH", "state what this edge does not establish")
        if not _s(row, "counterexample"):
            issues.add("error", "MISSING_COUNTEREXAMPLE", "give a paired counterexample or 'none found' with where you looked")
        url = _s(row, "url")
        for problem in url_hygiene(url) if url else []:
            issues.add("warning", "URL_HYGIENE", problem)

        if relation in DERIVATION and subject and obj:
            graph.setdefault(subject, set()).add(obj)
            graph.setdefault(obj, set())
        if relation == "wasAttributedTo" and subject and obj:
            attributed.setdefault(subject, set()).add(obj)

        exact = row.get("exact", "") or ""
        if relation == "wasQuotedFrom" and not str(exact).strip():
            issues.add("error", "MISSING_EXACT", "wasQuotedFrom needs an exact quote")
        if relation in DERIVATION and obj in sources:
            failure = load_source(obj)
            if failure:
                issues.add("error", "SOURCE_INTEGRITY", failure)
            elif str(exact).strip():
                res = anchor(texts[obj], row.get("prefix", ""), exact, row.get("suffix", ""))
                if res["status"] == "unique":
                    speaker = _s(row, "speaker")
                    if speaker:
                        quoted_speakers.setdefault(subject, set()).add(speaker)
                        if texts[obj].has_speakers:
                            actual = texts[obj].speaker_at(res["offset"])
                            if (actual or "").casefold() != speaker.casefold():
                                issues.add("error", "SPEAKER_MISMATCH", f"quote sits in {actual!r}'s turn, edge says {speaker!r}")
                        else:
                            issues.add("warning", "SPEAKER_UNVERIFIABLE", "source has no speaker-labelled turns")
                elif res["status"] == "ambiguous":
                    issues.add("error", "QUOTE_AMBIGUOUS", f"selector matches {res['count']} times; extend prefix/suffix until count == 1")
                elif res["status"] == "context_mismatch":
                    issues.add("error", "QUOTE_CONTEXT_MISMATCH", f"exact text occurs {res['exact_count']}x but never with this prefix/suffix (moved or re-attributed quote)")
                else:
                    issues.add("error", "QUOTE_NOT_FOUND", "exact text not found in the verified source")
        elif relation in DERIVATION and obj and obj not in sources and str(exact).strip():
            issues.add("warning", "QUOTE_UNCHECKED", f"object {obj!r} is not a registered source; selector not checked")

        when = _s(row, "date")
        if when:
            try:
                edge_when = parse_when(when)
                if edge_when[0] == "naive":
                    issues.add("warning", "NAIVE_TIMESTAMP", "timestamp without zone treated as UTC")
                if obj in sources and _s(sources[obj], "date"):
                    src_when = parse_when(_s(sources[obj], "date"))
                    if not not_before(edge_when, src_when):
                        issues.add("error", "CHRONOLOGY", f"edge dated {when} precedes source {obj} dated {_s(sources[obj], 'date')}")
            except ValueError as exc:
                issues.add("error", "BAD_DATE", str(exc))
        if subject in sources and obj in sources and _s(sources[subject], "date") and _s(sources[obj], "date"):
            try:
                if relation in DERIVATION and not not_before(parse_when(_s(sources[subject], "date")), parse_when(_s(sources[obj], "date"))):
                    issues.add("error", "CHRONOLOGY", f"{subject} predates the source {obj} it derives from")
            except ValueError as exc:
                issues.add("error", "BAD_DATE", str(exc))
        results.append({"edge_id": eid, "subject": subject, "relation": relation, "object": obj, "issues": issues.items})

    # ---- graph checks -------------------------------------------------------
    cycles = find_cycles(graph)
    for cycle in cycles:
        members = set(cycle)
        for r in results:
            if r["relation"] in DERIVATION and r["subject"] in members and r["object"] in members:
                r["issues"].append({"severity": "error", "code": "PROV_CYCLE", "detail": " -> ".join(cycle + [cycle[0]])})
    echo = []
    for subject, objects in graph.items():
        if len(objects) < 2:
            continue
        roots = set()
        for o in objects:
            roots |= roots_of(graph, o)
        if len(roots) == 1:
            root = next(iter(roots))
            finding = {"subject": subject, "outlets": sorted(objects), "root": root}
            echo.append(finding)
            for r in results:
                if r["subject"] == subject and r["relation"] in DERIVATION:
                    r["issues"].append({"severity": "error", "code": "ECHO_SINGLE_ROOT",
                                        "detail": f"{len(objects)} cited outlets all derive from one root {root!r}; independent corroboration not established"})
    for subject, agents in attributed.items():
        speakers = quoted_speakers.get(subject, set())
        clash = {s for s in speakers if s.casefold() not in {a.casefold() for a in agents}}
        if clash:
            for r in results:
                if r["subject"] == subject and r["relation"] == "wasAttributedTo":
                    r["issues"].append({"severity": "error", "code": "SPEAKER_CONFLICT",
                                        "detail": f"attributed to {sorted(agents)} but quoted speaker(s) {sorted(clash)}"})

    for r in results:
        r["status"] = "FAIL" if any(i["severity"] == "error" for i in r["issues"]) else "PASS"
    n_err = sum(1 for r in results for i in r["issues"] if i["severity"] == "error") + len(global_issues.errors())
    n_warn = sum(1 for r in results for i in r["issues"] if i["severity"] == "warning") + len(global_issues.items) - len(global_issues.errors())
    return {
        "summary": {"edges_checked": len(results), "edges_skipped_not_observed": len(skipped),
                    "edges_failed": sum(1 for r in results if r["status"] == "FAIL"),
                    "errors": n_err, "warnings": n_warn, "pass": n_err == 0},
        "global_issues": global_issues.items,
        "edges": results,
        "graph": {"cycles": cycles, "echo_single_root": echo,
                  "roots": sorted({x for n in graph for x in roots_of(graph, n)})},
        "skipped_not_observed": skipped,
        "note": "PASS means the selector is unique in a SHA-256-verified capture and the PROV graph is acyclic; it does not establish that the claim is true.",
    }


def find_cycles(graph):
    cycles, color, stack = [], {}, []

    def visit(node):
        color[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if color.get(nxt, 0) == 0:
                visit(nxt)
            elif color.get(nxt) == 1:
                cycle = stack[stack.index(nxt):]
                if sorted(cycle) not in [sorted(c) for c in cycles]:
                    cycles.append(list(cycle))
        stack.pop()
        color[node] = 2

    for node in sorted(graph):
        if color.get(node, 0) == 0:
            visit(node)
    return cycles


def roots_of(graph, node, _seen=None):
    seen = _seen if _seen is not None else set()
    if node in seen:
        return set()
    seen.add(node)
    nexts = graph.get(node, set())
    if not nexts:
        return {node}
    out = set()
    for n in nexts:
        out |= roots_of(graph, n, seen)
    return out


def render(result):
    s = result["summary"]
    lines = [f"edges checked: {s['edges_checked']}  failed: {s['edges_failed']}  errors: {s['errors']}  warnings: {s['warnings']}  skipped (not observed): {s['edges_skipped_not_observed']}"]
    for g in result["global_issues"]:
        lines.append(f"  [{g['severity']}] {g['code']}: {g['detail']}")
    for r in result["edges"]:
        lines.append(f"{r['status']}  {r['edge_id']}: {r['subject']} {r['relation']} {r['object']}")
        for i in r["issues"]:
            lines.append(f"    [{i['severity']}] {i['code']}: {i['detail']}")
    lines.append(result["note"])
    return "\n".join(lines)


def write_csv_report(result, path):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["edge_id", "status", "subject", "relation", "object", "codes", "details"])
        for r in result["edges"]:
            writer.writerow([safe_cell(x) for x in (
                r["edge_id"], r["status"], r["subject"], r["relation"], r["object"],
                ";".join(i["code"] for i in r["issues"]), " | ".join(i["detail"] for i in r["issues"]))])
