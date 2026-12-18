"""Cross-examination of assertions from 2+ AI models against the verified vault.

Each assertion (quoted passage, URL, number or date) extracted from assistant
messages is checked against SHA-256-verified, fulltext-indexed passages.

Statuses
--------
``VERIFIED_PRIMARY``                      backed by an exact vault locator + verified SHA-256
``CONVERGENT_UNVERIFIED``                 2+ models agree, but no primary passage supports it
``CONFLICT_RESOLVED_BY_PRIMARY``          models disagree; a primary passage settles which is right
``NUMERIC_OR_NEGATION_DRIFT``             real source context, but a number/date/negation was altered
``UNVERIFIABLE_METADATA_ONLY_OR_OMITTED`` the cited record is metadata-only or was not extracted
``UNVERIFIED_SINGLE_MODEL``               one model only, no primary support (added so that no row is forced into a wrong class)

Agreement between models is never treated as evidence.
"""

import math
import re

from . import catalogue as cat
from . import store
from .chats import load_sessions
from .errors import VaultError
from .textnorm import find_urls, normalize_ws, numbers, strip_negations, tokens

STOPWORDS = set("""
that this with from have were their there which about after before would could should into than then them they
also been being because between during under over only other such these those while where when what will your
dans pour avec cette sont être leurs elles mais plus comme tout tous selon entre
этот было были быть который которые также чтобы когда только после через между
""".split())

QUOTE_RE = re.compile(r"\"([^\"\n]{8,400})\"|“([^”\n]{8,400})”|«([^»\n]{8,400})»")
CITE_RE = re.compile(r"\[([A-Za-z][\w.\-]{0,30})\]")


def keywords(text):
    return {t for t in tokens(text) if len(t) >= 4 and not t.isdigit() and t not in STOPWORDS and not re.search(r"\d", t)}


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def extract_assertions(session):
    out = []
    for msg in session["messages"]:
        if msg["role"] != "assistant":
            continue
        for sentence in _sentences(msg["text"]):
            cited = CITE_RE.findall(sentence)
            base = {"model": session["model"], "session_id": session["session_id"], "context": sentence,
                    "cited": cited, "message_index": msg["index"]}
            quotes = [next(g for g in m.groups() if g) for m in QUOTE_RE.finditer(sentence)]
            for q in quotes:
                out.append(dict(base, kind="quote", value=normalize_ws(q).strip()))
            stripped = QUOTE_RE.sub(" ", sentence)
            no_cite = CITE_RE.sub(" ", stripped)
            for url in find_urls(no_cite):
                out.append(dict(base, kind="url", value=url.rstrip("/")))
            no_urls = re.sub(r"https?://\S+", " ", no_cite)
            for num in numbers(no_urls):
                out.append(dict(base, kind="number", value=num))
    return out


def _cluster_numbers(assertions):
    groups = []
    for a in assertions:
        kw = keywords(a["context"])
        a["_kw"] = kw
        placed = False
        for g in groups:
            gkw = g["kw"]
            shared = len(kw & gkw) if kw and gkw else 0
            same_value = any(x["value"] == a["value"] for x in g["items"])
            if shared and (shared / max(1, len(kw | gkw)) >= 0.5 or (same_value and shared >= 2)):
                g["items"].append(a)
                g["kw"] = gkw | kw
                placed = True
                break
        if not placed:
            groups.append({"kw": set(kw), "items": [a]})
    return groups


def cross_examine(root, models=None, min_models=2):
    sessions = load_sessions(root)
    if models:
        wanted = {m.strip() for m in models if m.strip()}
        sessions = [s for s in sessions if s["model"] in wanted]
    distinct = sorted({s["model"] for s in sessions})
    if len(distinct) < min_models:
        raise VaultError(f"cross-examination needs sessions from at least {min_models} distinct models; found {distinct or 'none'}")
    catalogue = cat.records_by_id(root)
    statuses = store.record_statuses(root)
    footer = store.coverage_footer(root)
    restricted = {rid for rid, st in statuses.items() if st != "indexed"} | {r for r in catalogue if r not in statuses}
    passages = []
    for record_id, locator, ref_type, text, links in store.indexed_passages(root):
        norm = normalize_ws(text).strip()
        passages.append({"record_id": record_id, "locator": locator, "text": norm, "low": norm.casefold(),
                         "kw": keywords(norm), "numbers": set(numbers(norm)), "links": {l.rstrip("/") for l in links + find_urls(norm)},
                         "neg_stripped": strip_negations(norm)})
    verified = {}

    def verify(record_id):
        if record_id not in verified:
            verified[record_id] = cat.verify_record(root, catalogue[record_id])
        return verified[record_id]

    def pool_for(cited):
        indexed_cited = [c for c in cited if c in catalogue and c not in restricted]
        if indexed_cited:
            return [p for p in passages if p["record_id"] in indexed_cited]
        return passages

    def cited_restricted(items):
        return sorted({c for a in items for c in a["cited"] if c in restricted})

    def evidence(hits):
        return [{"record_id": p["record_id"], "locator": p["locator"], "sha256_verified": verify(p["record_id"])} for p in hits[:3]]

    assertions = []
    for s in sessions:
        assertions.extend(extract_assertions(s))
    unknown_citations = sorted({c for a in assertions for c in a["cited"] if c not in catalogue})
    rows = []

    def no_support_status(items, cited_r):
        if cited_r:
            return "UNVERIFIABLE_METADATA_ONLY_OR_OMITTED"
        n_models = len({a["model"] for a in items})
        return "CONVERGENT_UNVERIFIED" if n_models >= 2 else "UNVERIFIED_SINGLE_MODEL"

    def add_row(kind, value, items, status_, primary=(), note="", extra=None):
        row = {"row_id": f"X{len(rows) + 1}", "kind": kind, "value": value, "status": status_,
               "models": sorted({a["model"] for a in items}), "sessions": sorted({a["session_id"] for a in items}),
               "assertions": [{"model": a["model"], "session_id": a["session_id"], "value": a["value"], "context": a["context"]} for a in items],
               "primary": list(primary), "note": note}
        if extra:
            row.update(extra)
        rows.append(row)

    # quotes: grouped by negation-stripped text so that negation conflicts meet
    quote_groups = {}
    for a in (x for x in assertions if x["kind"] == "quote"):
        quote_groups.setdefault(strip_negations(a["value"]), []).append(a)
    for key, items in quote_groups.items():
        cited = sorted({c for a in items for c in a["cited"]})
        pool = pool_for(cited)
        variants = {}
        for a in items:
            variants.setdefault(a["value"].casefold(), []).append(a)
        support = {v: [p for p in pool if v in p["low"]] for v in variants}
        supported = [v for v, hits in support.items() if hits]
        if len(variants) > 1 and supported:
            for v, group in variants.items():
                add_row("quote", group[0]["value"], group, "CONFLICT_RESOLVED_BY_PRIMARY", evidence(support[v] or support[supported[0]]),
                        "models disagree; the primary passage settles it", {"matches_primary": bool(support[v])})
            continue
        for v, group in variants.items():
            if support[v]:
                add_row("quote", group[0]["value"], group, "VERIFIED_PRIMARY", evidence(support[v]))
                continue
            cited_r = cited_restricted(group)
            drift = [p for p in pool if key and key in p["neg_stripped"]]
            if cited_r:
                add_row("quote", group[0]["value"], group, "UNVERIFIABLE_METADATA_ONLY_OR_OMITTED", note=f"cited record(s) {cited_r} are not fulltext-indexed")
            elif drift:
                add_row("quote", group[0]["value"], group, "NUMERIC_OR_NEGATION_DRIFT", evidence(drift),
                        "words match a primary passage only after removing negations: negation altered")
            else:
                add_row("quote", group[0]["value"], group, no_support_status(group, cited_r),
                        note="no primary passage contains this quote")

    # urls
    url_groups = {}
    for a in (x for x in assertions if x["kind"] == "url"):
        url_groups.setdefault(a["value"], []).append(a)
    for url, items in url_groups.items():
        hits = [p for p in passages if url in p["links"] or url.casefold() in p["low"]]
        if hits:
            add_row("url", url, items, "VERIFIED_PRIMARY", evidence(hits), "URL present in a primary passage (supports the link, not the claim around it)")
        else:
            cited_r = cited_restricted(items)
            add_row("url", url, items, no_support_status(items, cited_r), note="URL not found in any indexed primary passage")

    # numbers: clustered by context keywords
    for group in _cluster_numbers([x for x in assertions if x["kind"] == "number"]):
        items = group["items"]
        cited = sorted({c for a in items for c in a["cited"]})
        pool = pool_for(cited)
        # a primary passage is "the same context" when it shares at least half
        # (and at least two) of the content words of one model's sentence
        context_hits = [p for p in pool
                        if any(a["_kw"] and len(a["_kw"] & p["kw"]) >= max(2, math.ceil(0.5 * len(a["_kw"]))) for a in items)]
        values = {}
        for a in items:
            values.setdefault(a["value"], []).append(a)
        supported = {v for v in values if any(v in p["numbers"] for p in context_hits)}
        if len(values) > 1 and supported:
            for v, sub in values.items():
                hits = [p for p in context_hits if v in p["numbers"]] or [p for p in context_hits if p["numbers"] & supported]
                add_row("number", v, sub, "CONFLICT_RESOLVED_BY_PRIMARY", evidence(hits),
                        "models disagree on this figure; the primary passage settles it", {"matches_primary": v in supported})
            continue
        for v, sub in values.items():
            hits = [p for p in context_hits if v in p["numbers"]]
            cited_r = cited_restricted(sub)
            if hits:
                add_row("number", v, sub, "VERIFIED_PRIMARY", evidence(hits))
            elif cited_r:
                add_row("number", v, sub, "UNVERIFIABLE_METADATA_ONLY_OR_OMITTED", note=f"cited record(s) {cited_r} are not fulltext-indexed")
            elif context_hits:
                primary_values = sorted({n for p in context_hits for n in p["numbers"]})
                n_models = len({a["model"] for a in sub})
                note = "primary context found but the figure differs"
                if n_models >= 2:
                    note += f"; {n_models} models agree on the altered figure (agreement is not evidence)"
                add_row("number", v, sub, "NUMERIC_OR_NEGATION_DRIFT", evidence(context_hits), note,
                        {"primary_values": primary_values, "convergent": n_models >= 2})
            else:
                add_row("number", v, sub, no_support_status(sub, cited_r), note="no primary passage with this context and figure")

    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"models": distinct, "sessions": len(sessions), "assertions": len(assertions), "rows": rows,
            "counts": counts, "unknown_citations": unknown_citations, "coverage_footer": footer,
            "note": "Model agreement is never primary evidence. 'No support' is bounded by the coverage footer."}


def render(result):
    lines = [f"models: {', '.join(result['models'])}  sessions: {result['sessions']}  assertions: {result['assertions']}  rows: {len(result['rows'])}"]
    for status_, n in sorted(result["counts"].items()):
        lines.append(f"  {status_}: {n}")
    for r in result["rows"]:
        where = "; ".join(f"{p['record_id']} {p['locator']}" for p in r["primary"])
        lines.append(f"{r['row_id']} {r['status']:<38} {r['kind']:<6} {r['value'][:70]!r} models={r['models']} {('-> ' + where) if where else ''}")
        if r.get("note"):
            lines.append(f"    {r['note']}")
    if result["unknown_citations"]:
        lines.append(f"cited ids not in catalogue: {result['unknown_citations']}")
    lines.append(store.render_footer(result["coverage_footer"]))
    lines.append(result["note"])
    return "\n".join(lines)
