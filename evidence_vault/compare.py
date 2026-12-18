"""Zero-token lexical drift comparison and preservation coverage.

``compare A B`` reports byte equality, passage diffs, lost/added URLs,
changed numbers (decimals, percentages, ISO dates), attribution-verb shifts
and EN/FR/RU negation flips. No language model is involved.

``coverage A --against B C`` checks whether candidates preserve A. It never
claims semantic preservation and never grants permission to delete anything.
"""

import difflib
import os
import re
from collections import Counter

from . import catalogue as cat
from .errors import VaultError
from .extractors import extract_path
from .hashing import stream_sha256
from .textnorm import attribution_counts, find_urls, negation_profile, normalize_ws, numbers


class Side:
    def __init__(self, label, path, sha256, fulltext_allowed=True, record_id=None):
        self.label = label
        self.path = path
        self.sha256 = sha256
        self.fulltext_allowed = fulltext_allowed
        self.record_id = record_id
        self._extraction = None

    @property
    def extraction(self):
        if self._extraction is None:
            self._extraction = extract_path(self.path)
        return self._extraction


def resolve_side(spec, root=None):
    """A record id (when ``root`` is given and the id is catalogued) or a local file path."""
    if root:
        records = cat.records_by_id(root)
        if spec in records:
            record = records[spec]
            sha = cat.verify_record(root, record)
            return Side(spec, cat.source_path(root, record), sha, record.fulltext_allowed, spec)
    if not os.path.isfile(spec):
        raise VaultError(f"not a catalogued id or a readable file: {spec}")
    sha, _ = stream_sha256(spec)
    return Side(os.path.basename(spec), spec, sha, True, None)


def _sentences(text):
    flat = normalize_ws(text).strip()
    parts = re.split(r"(?<=[.!?…])\s+|\n+", flat)
    return [p.strip() for p in parts if p.strip()]


def _multiset_delta(a, b):
    ca, cb = Counter(a), Counter(b)
    return sorted((ca - cb).elements()), sorted((cb - ca).elements())


def compare_texts(text_a, text_b, links_a=(), links_b=(), redact=False):
    urls_a = list(dict.fromkeys(list(links_a) + find_urls(text_a)))
    urls_b = list(dict.fromkeys(list(links_b) + find_urls(text_b)))
    lost_numbers, added_numbers = _multiset_delta(numbers(text_a), numbers(text_b))
    att_a, att_b = attribution_counts(text_a), attribution_counts(text_b)
    attribution_shifts = {k: {"before": att_a.get(k, 0), "after": att_b.get(k, 0)}
                          for k in sorted(set(att_a) | set(att_b)) if att_a.get(k, 0) != att_b.get(k, 0)}
    sa, sb = _sentences(text_a), _sentences(text_b)
    matcher = difflib.SequenceMatcher(a=sa, b=sb, autojunk=False)
    flips, changed = [], []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        before, after = sa[i1:i2], sb[j1:j2]
        changed.append({"op": op, "before": before, "after": after})
        if op == "replace":
            pairs = []
            for old in before:
                best = max(after, key=lambda new: difflib.SequenceMatcher(a=old, b=new).ratio(), default=None)
                if best is not None:
                    pairs.append((old, best))
            for old, new in pairs:
                pa, pb = negation_profile(old), negation_profile(new)
                for lang in ("en", "fr", "ru"):
                    if pa[lang] != pb[lang]:
                        flips.append({"language": lang, "before_count": pa[lang], "after_count": pb[lang],
                                      "before": old, "after": new})
        else:
            for sentence in before + after:
                prof = negation_profile(sentence)
                for lang in ("en", "fr", "ru"):
                    if prof[lang]:
                        flips.append({"language": lang, "op": "deleted" if op == "delete" else "inserted",
                                      "before": sentence if op == "delete" else "", "after": sentence if op == "insert" else "",
                                      "before_count": prof[lang] if op == "delete" else 0,
                                      "after_count": prof[lang] if op == "insert" else 0})
    out = {
        "lost_urls": [u for u in urls_a if u not in urls_b],
        "added_urls": [u for u in urls_b if u not in urls_a],
        "lost_numbers": lost_numbers,
        "added_numbers": added_numbers,
        "attribution_shifts": attribution_shifts,
        "negation_flips": flips,
        "changed_passages": changed,
        "changed_passage_count": len(changed),
    }
    if redact:
        out["negation_flips"] = [{k: v for k, v in f.items() if k not in ("before", "after")} for f in flips]
        out["changed_passages"] = []
        out["redacted"] = "one side is fulltext_allowed false: passage text withheld, counts only"
    return out


def compare(spec_a, spec_b, root=None, allow_restricted=False):
    a, b = resolve_side(spec_a, root), resolve_side(spec_b, root)
    identical = a.sha256 == b.sha256
    result = {"a": {"label": a.label, "sha256": a.sha256}, "b": {"label": b.label, "sha256": b.sha256},
              "identical_bytes": identical}
    if identical:
        result.update({"lost_urls": [], "added_urls": [], "lost_numbers": [], "added_numbers": [],
                       "attribution_shifts": {}, "negation_flips": [], "changed_passages": [], "changed_passage_count": 0})
        return result
    redact = not (a.fulltext_allowed and b.fulltext_allowed) and not allow_restricted
    ea, eb = a.extraction, b.extraction
    result.update(compare_texts(ea.full_text(), eb.full_text(), ea.all_links(), eb.all_links(), redact=redact))
    result["warnings"] = ea.warnings + eb.warnings
    return result


def has_drift(result):
    """True when the comparison found anything a reviewer must look at."""
    return bool(result.get("lost_urls") or result.get("added_urls") or result.get("lost_numbers")
                or result.get("added_numbers") or result.get("attribution_shifts") or result.get("negation_flips"))


def render(result):
    lines = [f"A: {result['a']['label']} ({result['a']['sha256'][:12]})", f"B: {result['b']['label']} ({result['b']['sha256'][:12]})",
             f"identical_bytes: {result['identical_bytes']}"]
    for key in ("lost_urls", "added_urls", "lost_numbers", "added_numbers"):
        lines.append(f"{key}: {result.get(key, [])}")
    for k, v in result.get("attribution_shifts", {}).items():
        lines.append(f"attribution shift {k}: {v['before']} -> {v['after']}")
    for f in result.get("negation_flips", []):
        lines.append(f"NEGATION FLIP [{f['language']}] {f.get('before_count')} -> {f.get('after_count')}")
        if f.get("before") or f.get("after"):
            lines.append(f"    before: {f.get('before', '')}")
            lines.append(f"    after:  {f.get('after', '')}")
    lines.append(f"changed passages: {result.get('changed_passage_count', 0)}")
    for n, change in enumerate(result.get("changed_passages", []), start=1):
        lines.append(f"  [{n}] {change['op']}")
        for sentence in change["before"]:
            lines.append(f"    - {sentence}")
        for sentence in change["after"]:
            lines.append(f"    + {sentence}")
    if result.get("redacted"):
        lines.append(result["redacted"])
    return "\n".join(lines)


def _passage_set(side):
    return [normalize_ws(p.text).strip().casefold() for p in side.extraction.passages if p.text.strip()]


def coverage(spec_a, against, root=None):
    """Does the set of candidates preserve A?

    Returns one of ``byte_identical_verified``,
    ``extracted_content_matches_review_required`` or
    ``preservation_not_established``.
    """
    if not against:
        raise VaultError("coverage needs at least one --against candidate")
    if spec_a in against:
        raise VaultError("refusing self-comparison: A is listed among its own candidates")
    a = resolve_side(spec_a, root)
    sides = [resolve_side(spec, root) for spec in against]
    for side in sides:
        if os.path.realpath(side.path) == os.path.realpath(a.path):
            raise VaultError(f"refusing self-comparison: {side.label} is the same file as A")
    note = ("Lexical or byte checks only. A match is not semantic preservation and is never "
            "permission to delete, move or overwrite any source.")
    identical = [s.label for s in sides if s.sha256 == a.sha256]
    if identical:
        return {"a": a.label, "status": "byte_identical_verified", "identical_to": identical, "note": note}
    target = _passage_set(a)
    pool = set()
    for side in sides:
        pool.update(_passage_set(side))
    missing = [p for p in target if p not in pool]
    if target and not missing:
        status = "extracted_content_matches_review_required"
    else:
        status = "preservation_not_established"
    out = {"a": a.label, "status": status, "passages_in_a": len(target), "passages_missing": len(missing),
           "candidates": [s.label for s in sides], "note": note}
    if a.fulltext_allowed:
        out["missing_examples"] = missing[:5]
    return out
