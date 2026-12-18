"""Deterministic W3C TextQuoteSelector anchoring with a uniqueness requirement.

A selector ``{prefix, exact, suffix}`` is accepted only when the normalised
concatenation ``prefix + exact + suffix`` occurs exactly once (``count == 1``)
in the normalised source text. Normalisation is limited to harmless
differences: markup removal, Unicode NFC and whitespace collapsing. Case,
punctuation, digits and negations are never normalised away.
"""

import os
import re

from .extractors import extract_path, html_blocks
from .textnorm import normalize_ws

SPEAKER_RE = re.compile(r"^\s*([A-ZА-ЯЁ][\w .’'\-]{0,50}?)\s*:\s+(?=\S)")


def _lines_for(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".html", ".htm"):
        with open(path, "rb") as handle:
            raw = handle.read().decode("utf-8", errors="replace")
        return [block for block, _ in html_blocks(raw)]
    if ext in (".txt", ".md", ".markdown", ""):
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8-sig", errors="replace").splitlines()
    return [p.text for p in extract_path(path).passages]


class SourceText:
    """Normalised text of one source plus speaker segments (``NAME: ...`` lines)."""

    def __init__(self, lines):
        parts, segments, pos, speaker = [], [], 0, None
        for line in lines:
            norm = normalize_ws(line).strip()
            if not norm:
                continue
            m = SPEAKER_RE.match(norm)
            if m:
                speaker = m.group(1).strip()
            if parts:
                pos += 1
            start = pos
            parts.append(norm)
            pos += len(norm)
            segments.append((start, pos, speaker))
        self.text = " ".join(parts)
        self.segments = segments
        self.has_speakers = any(s for _, _, s in segments)

    @classmethod
    def from_path(cls, path):
        return cls(_lines_for(path))

    @classmethod
    def from_string(cls, text):
        if re.search(r"</?[a-zA-Z][^>]*>", text):
            return cls([b for b, _ in html_blocks(text)])
        return cls(text.splitlines())

    def speaker_at(self, offset):
        for start, end, speaker in self.segments:
            if start <= offset <= end:
                return speaker
        return None


def count_occurrences(haystack, needle):
    if not needle:
        return 0
    count, start = 0, 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            return count
        count += 1
        start = idx + 1


def anchor(source, prefix, exact, suffix):
    """Resolve a TextQuoteSelector against a SourceText.

    Returns a dict with ``status`` in {"unique", "not_found", "ambiguous",
    "context_mismatch"}, the count, and the offset of ``exact`` when unique.
    """
    prefix_n = normalize_ws(prefix or "")
    exact_n = normalize_ws(exact or "").strip()
    suffix_n = normalize_ws(suffix or "")
    if not exact_n:
        return {"status": "not_found", "count": 0, "detail": "empty exact"}
    needle = normalize_ws(prefix_n + exact_n + suffix_n).strip()
    lead = len(normalize_ws(prefix_n).lstrip())
    hay = source.text
    count = count_occurrences(hay, needle)
    exact_count = count_occurrences(hay, exact_n)
    result = {"count": count, "exact_count": exact_count}
    if count == 1:
        result["status"] = "unique"
        result["offset"] = hay.find(needle) + lead
        return result
    if count > 1:
        result["status"] = "ambiguous"
        return result
    result["status"] = "context_mismatch" if exact_count else "not_found"
    return result
