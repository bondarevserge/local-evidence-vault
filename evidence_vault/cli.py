"""Command-line interface: ``python3 -m evidence_vault <command> ...``.

Note for maintainers: every literal percent sign in an argparse ``help=``
string must be written ``%%`` (Python 3.14 validates help strings eagerly).
"""

import argparse
import json
import os
import sys

from . import __version__
from . import catalogue as cat
from . import chats, compare as cmp, crossexam, prov, store
from .errors import VaultError

EXIT_FINDINGS = 1


def _root(args):
    return os.path.abspath(args.root or os.environ.get("EVIDENCE_VAULT_ROOT") or ".")


def _emit(args, payload, text):
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(text)


def cmd_init(args):
    result = cat.init_vault(args.path or _root(args))
    _emit(args, result, f"vault ready at {result['root']} (catalogue created: {result['catalogue_created']})")
    return 0


def cmd_add(args):
    row = cat.add_record(_root(args), args.path, args.id, lane=args.lane, classification=args.classification,
                         source_status=args.source_status, fulltext_allowed=args.fulltext_allowed)
    _emit(args, row, f"added {row['id']} {row['path']} sha256={row['sha256']} bytes={row['bytes']} fulltext_allowed={row['fulltext_allowed']}")
    return 0


def cmd_index(args):
    report = store.build_index(_root(args))
    text = (f"engine: {report['engine']}  catalogued: {report['catalogued_total']}  indexed: {len(report['indexed'])}  "
            f"metadata_only: {len(report['metadata_only'])}  omitted/errored: {len(report['omitted'])}")
    for o in report["omitted"]:
        text += f"\n  {o['id']}: {o['status']} {o['error']}"
    _emit(args, report, text)
    return 0


def cmd_search(args):
    result = store.search(_root(args), args.query, args.limit)
    _emit(args, result, store.render_search(result))
    return 0


def cmd_extract(args):
    result = store.extract_record(_root(args), args.id, args.locator, allow_restricted=args.allow_restricted)
    lines = [f"{args.id} sha256 ok {result['sha256_verified'][:12]}"]
    for p in result["passages"]:
        lines.append(f"[{p['locator']}] {p['text']}")
        for link in p["links"]:
            lines.append(f"    link: {link}")
    for w in result["warnings"]:
        lines.append(f"warning: {w}")
    _emit(args, result, "\n".join(lines))
    return 0


def cmd_coverage(args):
    root = _root(args)
    if args.target:
        if not args.against:
            raise VaultError("coverage A requires --against B [C ...]")
        result = cmp.coverage(args.target, args.against, root=root if os.path.isfile(cat.catalogue_path(root)) else None)
        _emit(args, result, f"{result['status']}\n{result['note']}")
        return 0 if result["status"] != "preservation_not_established" else EXIT_FINDINGS
    footer = store.coverage_footer(root)
    _emit(args, footer, store.render_footer(footer))
    return 0


def cmd_issue_add(args):
    event = store.add_issue(_root(args), args.id, args.note, args.kind, args.locator)
    _emit(args, event, f"{event['issue_id']} added for {event['record_id']}")
    return 0


def cmd_issues(args):
    issues = store.list_issues(_root(args), args.status)
    text = "\n".join(f"{i['issue_id']} [{i['status']}] {i['record_id']} {i['kind']}: {i['note']}" for i in issues) or "no issues"
    _emit(args, issues, text)
    return 0


def cmd_issue_review(args):
    event = store.review_issue(_root(args), args.issue_id, args.status, args.note)
    _emit(args, event, f"{event['issue_id']} -> {event['status']}")
    return 0


def cmd_audit(args):
    result = store.audit(_root(args))
    lines = [f"{r['id']}: {r['status']}" for r in result["records"]]
    lines.append(f"index: {result['index_state']}  all sources ok: {result['ok']}")
    _emit(args, result, "\n".join(lines))
    return 0 if result["ok"] else EXIT_FINDINGS


def cmd_status(args):
    result = store.status(_root(args))
    _emit(args, result, json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_verify_claims(args):
    vault_root = _root(args) if os.path.isfile(cat.catalogue_path(_root(args))) else None
    result = prov.verify_claims(args.sources, args.edges, captures_dir=args.captures, vault_root=vault_root,
                                observed_only=args.observed_only)
    if args.csv_out:
        prov.write_csv_report(result, args.csv_out)
    _emit(args, result, prov.render(result))
    return 0 if result["summary"]["pass"] else EXIT_FINDINGS


def cmd_compare(args):
    root = _root(args)
    result = cmp.compare(args.a, args.b, root=root if os.path.isfile(cat.catalogue_path(root)) else None,
                         allow_restricted=args.allow_restricted)
    _emit(args, result, cmp.render(result))
    return 1 if cmp.has_drift(result) else 0


def cmd_ingest(args):
    result = chats.ingest(_root(args), args.files, keywords=args.exclude_keyword or (), model_override=args.model)
    _emit(args, result, (f"files: {result['files']}  sessions: {result['sessions']}  messages: {result['messages']}  "
                         f"redactions: {result['redactions']}  models stored: {result['models']}"))
    return 0


def cmd_cross(args):
    result = crossexam.cross_examine(_root(args), models=args.models)
    _emit(args, result, crossexam.render(result))
    return 0 if all(r["status"] == "VERIFIED_PRIMARY" for r in result["rows"]) else 1


def cmd_mcp(args):
    from .mcp_server import serve
    return serve(_root(args))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m evidence_vault",
        description="Local, vector-free evidence vault: 100% standard library, read-only sources, verified locators.",
    )
    parser.add_argument("--version", action="version", version=f"local-evidence-vault {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", "-r", help="vault root (default: $EVIDENCE_VAULT_ROOT or the current directory)")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    p = sub.add_parser("init", parents=[common], help="create catalogue.json and .vault-state/")
    p.add_argument("path", nargs="?", help="vault root to initialise")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add", parents=[common], help="hash a file and append it to catalogue.json (source untouched)")
    p.add_argument("path", help="file path relative to the vault root")
    p.add_argument("--id", required=True, help="unique record id, e.g. E1")
    p.add_argument("--lane", default="", help="lane label, e.g. research")
    p.add_argument("--classification", default="", help="classification label, e.g. report")
    p.add_argument("--source-status", default="unreviewed", help="source status label")
    p.add_argument("--fulltext-allowed", action="store_true",
                   help="allow body text to be indexed (default: metadata only, i.e. 0%% of body text)")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("index", parents=[common], help="rebuild the disposable SQLite index (re-verifies every file)")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("search", parents=[common], help="search passages; every hit is SHA-256 re-verified")
    p.add_argument("query", help='words, "exact phrase", OR, prefix*')
    p.add_argument("--limit", type=int, default=20, help="maximum hits (default 20)")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("extract", parents=[common], help="print passages of one record with exact locators")
    p.add_argument("id", help="record id")
    p.add_argument("--locator", help='restrict to a locator, e.g. "p. 2" or "footnote 1"')
    p.add_argument("--allow-restricted", action="store_true",
                   help="local human use only: print body text of a fulltext_allowed false record (never via MCP)")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("coverage", parents=[common],
                       help="no argument: negative-coverage footer; A --against B C: preservation check")
    p.add_argument("target", nargs="?", help="record id or file A")
    p.add_argument("--against", nargs="+", help="candidate record ids or files")
    p.set_defaults(func=cmd_coverage)

    p = sub.add_parser("issue-add", parents=[common], help="append an issue to .vault-state/issues.jsonl")
    p.add_argument("id", help="record id")
    p.add_argument("--note", required=True, help="what is wrong or uncertain")
    p.add_argument("--kind", default="note", help="issue kind, e.g. date-conflict")
    p.add_argument("--locator", help="locator the issue refers to")
    p.set_defaults(func=cmd_issue_add)

    p = sub.add_parser("issues", parents=[common], help="list issues")
    p.add_argument("--status", choices=store.ISSUE_STATUSES, help="filter by status")
    p.set_defaults(func=cmd_issues)

    p = sub.add_parser("issue-review", parents=[common], help="append a review decision to an issue")
    p.add_argument("issue_id", help="issue id, e.g. I1")
    p.add_argument("--status", required=True, choices=store.ISSUE_STATUSES, help="new status")
    p.add_argument("--note", default="", help="review note")
    p.set_defaults(func=cmd_issue_review)

    p = sub.add_parser("audit", parents=[common], help="re-verify every catalogued file and index freshness")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("status", parents=[common], help="vault status and coverage footer")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("verify-claims", parents=[common], help="TextQuoteSelector (count == 1) + PROV-DM graph check")
    p.add_argument("sources", help="sources.csv or sources.json")
    p.add_argument("edges", help="claims_edges.csv or claims_edges.json")
    p.add_argument("--captures", help="folder holding source captures (default: folder of the sources file)")
    p.add_argument("--observed-only", action="store_true", help="check only edges marked observed")
    p.add_argument("--csv-out", help="write a formula-safe CSV report")
    p.set_defaults(func=cmd_verify_claims)

    p = sub.add_parser("compare", parents=[common], help="zero-token drift report between A and B")
    p.add_argument("a", help="record id or file")
    p.add_argument("b", help="record id or file")
    p.add_argument("--allow-restricted", action="store_true", help="show passage text even for restricted records (local use)")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("ingest-chats", parents=[common], help="ingest exported AI conversations offline (redacted)")
    p.add_argument("files", nargs="+", help="conversations.json, *.md or *.jsonl exports")
    p.add_argument("--exclude-keyword", action="append", help="keyword to redact (repeatable)")
    p.add_argument("--model", help="override the model label for these files")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("cross-examine", parents=[common], help="check multi-model assertions against primary passages")
    p.add_argument("--models", nargs="+", help="restrict to these model labels, e.g. claude chatgpt codex")
    p.set_defaults(func=cmd_cross)

    p = sub.add_parser("mcp", parents=[common], help="run the stdio MCP server")
    p.set_defaults(func=cmd_mcp)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except VaultError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except (OSError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
