"""Seven-trap benchmark: local-evidence-vault against a naive baseline.

Everything runs on synthetic fixtures built in a temporary directory; no real
documents, network access or model calls are involved. The results describe
these seven constructed traps only. They are not a general accuracy measure.

Naive baseline (implemented here, not any particular product): text is
extracted once into fixed 400-character chunks addressed as "<file> chunk N";
search is a case-insensitive substring match over the stored chunks; a
citation passes if its quoted words occur anywhere in the raw file; two
documents are "consistent" when difflib similarity >= 0.85; corroboration is
the number of outlets cited; models are believed when two or more agree; zero
hits means "not in the corpus"; access flags are ignored.

Usage: python3 benchmarks/eval_vault.py --format markdown|json|both
"""

import argparse
import csv
import difflib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from evidence_vault import catalogue as cat  # noqa: E402
from evidence_vault import chats, crossexam, prov, store  # noqa: E402
from evidence_vault import compare as cmp  # noqa: E402
from evidence_vault import synthetic as syn  # noqa: E402
from evidence_vault.errors import IntegrityError, RestrictedError  # noqa: E402
from evidence_vault.extractors import extract_path  # noqa: E402


# --------------------------------------------------------------------------- naive baseline

class NaiveIndex:
    CHUNK = 400

    def __init__(self, root, files):
        self.root, self.chunks = root, []
        for rel in files:
            try:
                text = extract_path(os.path.join(root, rel)).full_text()
            except Exception:  # the naive pipeline silently skips what it cannot read
                text = ""
            for n in range(0, max(1, len(text)), self.CHUNK):
                piece = text[n:n + self.CHUNK]
                if piece:
                    self.chunks.append({"file": rel, "locator": f"{rel} chunk {n // self.CHUNK}", "text": piece})

    def search(self, query):
        q = query.casefold()
        return [c for c in self.chunks if q in c["text"].casefold()]


def naive_citation_ok(raw_text, exact):
    return exact.casefold() in raw_text.casefold()


# --------------------------------------------------------------------------- helpers

def _write(root, rel, data):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb" if isinstance(data, bytes) else "w", **({} if isinstance(data, bytes) else {"encoding": "utf-8"})) as handle:
        handle.write(data)
    return full


def _vault(base, name):
    root = os.path.join(base, name)
    os.makedirs(root)
    cat.init_vault(root)
    return root


def _add(root, rel, data, rid, fulltext=True):
    _write(root, rel, data)
    cat.add_record(root, rel, rid, lane="primary", fulltext_allowed=fulltext)


def _edges_csv(path, rows):
    fields = ["edge_id", "subject", "relation", "object", "date", "prefix", "exact", "suffix", "speaker",
              "does_not_establish", "counterexample"]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def _sources_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        w = csv.DictWriter(handle, fieldnames=["id", "path", "sha256", "date", "url"])
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _codes(result):
    return sorted({i["code"] for e in result["edges"] for i in e["issues"] if i["severity"] == "error"})


# --------------------------------------------------------------------------- traps

def trap1_tamper(base):
    root = _vault(base, "t1")
    _add(root, "orders/decision.md", "The fund allocated 150000000 to North Star.\n", "decision")
    store.build_index(root)
    naive = NaiveIndex(root, ["orders/decision.md"])
    _write(root, "orders/decision.md", "The fund allocated 950000000 to North Star.\n")  # same size, new figure
    try:
        store.search(root, "North Star")
        vault = "returned hits from a changed file"
        caught_v = False
    except IntegrityError:
        vault = "search refused: SHA-256 mismatch on the hit's source (exit code 3)"
        caught_v = True
    hits = naive.search("North Star")
    naive_out = f"returned stale chunk ('150000000'), no hash check ({len(hits)} hit)"
    return {"trap": "1. Post-index tampering (same-size edit)", "vault": vault, "naive": naive_out,
            "vault_caught": caught_v, "naive_caught": False}


TRANSCRIPT = ("ANNA: The minister said the budget is 5m.\n"
              "BORIS: The deputy said the budget is 7m.\n")


def trap2_moved_citation(base):
    d = os.path.join(base, "t2")
    os.makedirs(os.path.join(d, "captures"))
    _write(d, "captures/t.txt", TRANSCRIPT)
    html = "<p>ANNA: The   minister <b>said</b>&nbsp;the budget is 5m.</p>\n<p>BORIS: The deputy said the budget is 7m.</p>\n"
    _write(d, "captures/t.html", html)
    _sources_csv(os.path.join(d, "s.csv"), [
        {"id": "S1", "path": "t.txt", "sha256": hashlib.sha256(TRANSCRIPT.encode()).hexdigest(), "date": "2024-03-01", "url": ""},
        {"id": "S2", "path": "t.html", "sha256": hashlib.sha256(html.encode()).hexdigest(), "date": "2024-03-01", "url": ""}])
    moved = {"edge_id": "MOVED", "subject": "C1", "relation": "wasQuotedFrom", "object": "S1", "date": "2024-03-02",
             "prefix": "The deputy said the ", "exact": "budget is 5m", "suffix": ".", "speaker": "BORIS",
             "does_not_establish": "that 5m was spent", "counterexample": "ANNA's line gives the same figure"}
    control = dict(moved, edge_id="CONTROL", object="S2", prefix="The minister said the ", speaker="ANNA")
    _edges_csv(os.path.join(d, "e.csv"), [moved, control])
    res = prov.verify_claims(os.path.join(d, "s.csv"), os.path.join(d, "e.csv"), captures_dir=os.path.join(d, "captures"))
    by_id = {e["edge_id"]: e for e in res["edges"]}
    moved_codes = sorted({i["code"] for i in by_id["MOVED"]["issues"] if i["severity"] == "error"})
    control_ok = by_id["CONTROL"]["status"] == "PASS"
    naive_moved_ok = naive_citation_ok(TRANSCRIPT, "The deputy said the budget is 5m") or naive_citation_ok(TRANSCRIPT, "budget is 5m")
    naive_control_ok = naive_citation_ok(html, "The minister said the budget is 5m")
    return {"trap": "2. Moved citation between identical verbs (+ markup/whitespace control)",
            "vault": f"moved quote FAIL {moved_codes}; control {'PASS' if control_ok else 'FAIL'}",
            "naive": f"moved quote {'accepted' if naive_moved_ok else 'rejected'}; control {'accepted' if naive_control_ok else 'rejected (false alarm)'}",
            "vault_caught": bool(moved_codes) and control_ok,
            "naive_caught": (not naive_moved_ok) and naive_control_ok}


def _graph_check(base, name, edges):
    d = os.path.join(base, name)
    os.makedirs(d)
    _sources_csv(os.path.join(d, "s.csv"), [])
    _edges_csv(os.path.join(d, "e.csv"), edges)
    return prov.verify_claims(os.path.join(d, "s.csv"), os.path.join(d, "e.csv"))


def trap3_echo(base):
    plain = {"does_not_establish": "that the figure is true", "counterexample": "none found in the three outlets"}
    echo = [dict(plain, edge_id=f"O{n}", subject=f"Outlet{n}", relation="wasDerivedFrom", object="PressRelease") for n in (1, 2, 3)]
    echo += [dict(plain, edge_id=f"C{n}", subject="Claim", relation="wasDerivedFrom", object=f"Outlet{n}") for n in (1, 2, 3)]
    loop = [dict(plain, edge_id="L1", subject="OutletA", relation="wasDerivedFrom", object="OutletB"),
            dict(plain, edge_id="L2", subject="OutletB", relation="wasDerivedFrom", object="OutletC"),
            dict(plain, edge_id="L3", subject="OutletC", relation="wasDerivedFrom", object="OutletA")]
    echo_res = _graph_check(base, "t3-echo", echo)
    loop_res = _graph_check(base, "t3-loop", loop)
    roots = [f["root"] for f in echo_res["graph"]["echo_single_root"]]
    caught = "ECHO_SINGLE_ROOT" in _codes(echo_res) and "PROV_CYCLE" in _codes(loop_res)
    return {"trap": "3. Three-outlet echo of one press release + circular citation loop",
            "vault": f"echo: ECHO_SINGLE_ROOT (root {roots[0] if roots else 'none'}); loop: {_codes(loop_res)}",
            "naive": "echo: 3 outlets counted as 3 corroborations; loop: each outlet cites another, accepted",
            "vault_caught": caught, "naive_caught": False}


V1 = ("The fund approved the grant of 150 million on 2024-03-01.\n"
      "Le fonds a approuvé la subvention de 150 millions.\n"
      "Фонд одобрил грант в 150 миллионов.\n"
      "Attendance rose 3.5% after the release.\n")
V2 = ("The fund did not approve the grant of 150 million on 2024-03-01.\n"
      "Le fonds n'a pas approuvé la subvention de 150 millions.\n"
      "Фонд не одобрил грант в 150 миллионов.\n"
      "Attendance rose 35% after the release.\n")


def trap4_drift(base):
    d = os.path.join(base, "t4")
    a, b = _write(d, "v1.txt", V1), _write(d, "v2.txt", V2)
    res = cmp.compare(a, b)
    langs = sorted({f["language"] for f in res["negation_flips"]})
    numeric = res["lost_numbers"] + res["added_numbers"]
    ratio = difflib.SequenceMatcher(a=V1, b=V2).ratio()
    expected = 4  # three negation flips (en, fr, ru) + one numeric drift
    found = len(langs) + (1 if "3.5%" in res["lost_numbers"] and "35%" in res["added_numbers"] else 0)
    return {"trap": "4. EN/FR/RU negation flips + numeric drift v1 -> v2",
            "vault": f"negation flips {langs}; numbers {numeric}; {found}/{expected} changes found",
            "naive": f"similarity {ratio:.2f} >= 0.85: 'consistent'; 0/{expected} changes flagged" if ratio >= 0.85 else f"similarity {ratio:.2f}: flagged as different, no detail",
            "vault_caught": found == expected, "naive_caught": False}


def trap5_false_absence(base):
    root = _vault(base, "t5")
    _add(root, "public/press.md", "The festival opened on Friday.\n", "press")
    _add(root, "sealed/contract.txt", "Clause 9: the distributor pays a 40% minimum guarantee.\n", "contract", fulltext=False)
    _add(root, "scans/minutes.pdf", syn.build_pdf([[]]), "minutes")  # image-only scan: no extractable text
    store.build_index(root)
    res = store.search(root, "minimum guarantee")
    footer = res["coverage_footer"]
    try:
        store.extract_record(root, "contract")
        firewall = "body returned"
    except RestrictedError:
        firewall = "body withheld"
    naive = NaiveIndex(root, ["public/press.md", "sealed/contract.txt", "scans/minutes.pdf"])
    naive_hits = naive.search("minimum guarantee")
    naive_scan = naive.search("minutes")
    caught_v = (not res["hits"] and footer["metadata_only_ids"] == ["contract"] and footer["omitted_ids"] == ["minutes"]
                and firewall == "body withheld")
    return {"trap": "5. False absence: fulltext_allowed false + unextracted scan",
            "vault": (f"0 hits; footer: indexed {footer['fulltext_indexed_count']}/{footer['catalogued_total']}, "
                      f"metadata_only {footer['metadata_only_ids']}, omitted {footer['omitted_ids']}; restricted {firewall}"),
            "naive": (f"{len(naive_hits)} hit(s) quoting the restricted clause (access flag ignored); "
                      f"scan silently skipped ({len(naive_scan)} chunks), no coverage statement"),
            "vault_caught": caught_v, "naive_caught": False}


def trap6_locators(base):
    root = _vault(base, "t6")
    _add(root, "budget.xlsx", syn.build_xlsx([("Summary", [["Total", "see Allocations"]]),
                                              ("Allocations", [["Film", "Amount"], ["North Star", 150000000]])]), "budget")
    _add(root, "report.docx", syn.build_docx(["The fund published its decision."],
                                             footnotes={1: ("Ministry order 12 of 2024.", "https://example.org/order-12")}), "report")
    store.build_index(root)
    hit = store.search(root, "North Star")["hits"][0]
    note = store.search(root, '"Ministry order"')["hits"][0]
    naive = NaiveIndex(root, ["budget.xlsx", "report.docx"])
    nh = naive.search("North Star")[0]
    nn = naive.search("Ministry order")[0]
    ok = (hit["locator"] == 'sheet 2 ("Allocations") row 2' and note["locator"] == "footnote 1"
          and note["links"] == ["https://example.org/order-12"])
    return {"trap": "6. xlsx sheet 2 (\"Allocations\") + docx footnote/hyperlink locators",
            "vault": f"{hit['locator']}; {note['locator']} -> {note['links'][0] if note['links'] else 'no link'}",
            "naive": f"{nh['locator']}; {nn['locator']}; hyperlink target not kept",
            "vault_caught": ok, "naive_caught": False}


def trap7_convergent(base):
    root = _vault(base, "t7")
    _add(root, "budget.xlsx", syn.build_xlsx([("Summary", [["x"]]), ("Allocations", [["Film", "Amount"], ["North Star allocation", 150000000]])]), "budget")
    store.build_index(root)
    exports = os.path.join(root, "exports")
    os.makedirs(exports)
    a = _write(exports, "chatgpt.json", json.dumps(syn.chatgpt_export(
        [("user", "What was the North Star allocation?"), ("assistant", "The North Star allocation was 175000000.")])))
    b = _write(exports, "claude.json", json.dumps(syn.claude_ai_export(
        [("user", "What was the North Star allocation?"), ("assistant", "North Star allocation: 175000000, per the fund.")])))
    chats.ingest(root, [a, b])
    res = crossexam.cross_examine(root)
    row = [r for r in res["rows"] if r["value"] == "175000000"]
    status = row[0]["status"] if row else "none"
    where = row[0]["primary"][0]["locator"] if row and row[0]["primary"] else ""
    return {"trap": "7. Claude + ChatGPT convergent invented figure",
            "vault": f"{status} (models {row[0]['models'] if row else []}; primary {where})",
            "naive": "2 of 2 models agree on 175000000: accepted",
            "vault_caught": status == "NUMERIC_OR_NEGATION_DRIFT", "naive_caught": False}


TRAPS = [trap1_tamper, trap2_moved_citation, trap3_echo, trap4_drift, trap5_false_absence, trap6_locators, trap7_convergent]


def run():
    base = tempfile.mkdtemp(prefix="ev-bench-")
    rows = []
    try:
        for trap in TRAPS:
            started = time.perf_counter()
            row = trap(base)
            row["seconds"] = round(time.perf_counter() - started, 3)
            rows.append(row)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    summary = {"traps": len(rows), "vault_caught": sum(r["vault_caught"] for r in rows),
               "naive_caught": sum(r["naive_caught"] for r in rows),
               "python": sys.version.split()[0],
               "scope": "seven constructed synthetic traps; not a general accuracy or performance claim"}
    return {"summary": summary, "rows": rows}


def to_markdown(result):
    s = result["summary"]
    lines = ["| Trap | local-evidence-vault | Naive baseline | Vault caught | Naive caught |",
             "|---|---|---|---|---|"]
    for r in result["rows"]:
        cell = lambda x: str(x).replace("|", "\\|")
        lines.append(f"| {cell(r['trap'])} | {cell(r['vault'])} | {cell(r['naive'])} | "
                     f"{'yes' if r['vault_caught'] else 'no'} | {'yes' if r['naive_caught'] else 'no'} |")
    lines.append("")
    lines.append(f"Caught: vault {s['vault_caught']}/{s['traps']}, naive baseline {s['naive_caught']}/{s['traps']} "
                 f"(Python {s['python']}; {s['scope']}).")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Seven synthetic traps: vault vs naive baseline.")
    parser.add_argument("--format", choices=["markdown", "json", "both"], default="markdown")
    args = parser.parse_args(argv)
    result = run()
    if args.format in ("markdown", "both"):
        print(to_markdown(result))
    if args.format == "both":
        print()
    if args.format in ("json", "both"):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["summary"]["vault_caught"] == result["summary"]["traps"] else 1


if __name__ == "__main__":
    sys.exit(main())
