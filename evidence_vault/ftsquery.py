"""Safe parsing of user search queries.

Supported on purpose: ``"exact phrase"``, ``OR`` (upper case, between terms),
and ``prefix*``. Everything else is treated as literal words: every term is
re-quoted before it reaches SQLite, so stray punctuation, column filters
(``col:``), ``NEAR``, ``NOT``, ``^`` or parentheses can never be executed as
FTS5 syntax and can never crash the engine.
"""

import re
from dataclasses import dataclass

WORD_RE = re.compile(r"[\w]+(?:['’][\w]+)*", re.UNICODE)


@dataclass(frozen=True)
class Term:
    text: str
    prefix: bool = False
    phrase: bool = False


def _words(text):
    return WORD_RE.findall(text)


def parse_query(query):
    """Return a list of OR-groups; the groups are combined with AND.

    Example: ``budget OR funding "state fund" kino*`` ->
    ``[[budget, funding], ["state fund"], [kino*]]``.
    """
    if not isinstance(query, str):
        return []
    tokens = []
    pattern = re.compile(r'"([^"]*)"|(\S+)')
    for match in pattern.finditer(query):
        if match.group(1) is not None:
            words = _words(match.group(1))
            if words:
                tokens.append(Term(" ".join(words), phrase=len(words) > 1))
            continue
        raw = match.group(2)
        if raw == "OR":
            tokens.append("OR")
            continue
        prefix = raw.endswith("*") and len(raw) > 1
        words = _words(raw)
        for i, word in enumerate(words):
            is_last = i == len(words) - 1
            tokens.append(Term(word, prefix=prefix and is_last and raw.rstrip("*").endswith(word)))
    groups = []
    pending_or = False
    for tok in tokens:
        if tok == "OR":
            pending_or = bool(groups)
            continue
        if pending_or and groups:
            groups[-1].append(tok)
        else:
            groups.append([tok])
        pending_or = False
    return groups


def to_fts5(groups):
    """Render parsed groups as a safe FTS5 MATCH expression."""
    rendered = []
    for group in groups:
        parts = []
        for term in group:
            escaped = term.text.replace('"', '""')
            parts.append(f'"{escaped}"*' if term.prefix else f'"{escaped}"')
        rendered.append(parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")")
    return " AND ".join(rendered)


def _norm(text):
    return re.sub(r"\s+", " ", text.casefold())


def matches_literal(groups, text):
    """Literal case-insensitive substring fallback used when FTS5 is absent."""
    if not groups:
        return False
    hay = _norm(text)
    for group in groups:
        if not any(_norm(term.text) in hay for term in group):
            return False
    return True
