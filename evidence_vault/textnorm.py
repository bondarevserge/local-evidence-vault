"""Shared text normalisation, number/date/URL/negation extraction (EN, FR, RU)."""

import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from .extractors import find_urls, html_blocks

NEGATIONS = {
    "en": {"not", "no", "never", "none", "neither", "nor", "without", "cannot"},
    "fr": {"ne", "pas", "jamais", "aucun", "aucune", "rien", "sans", "ni", "nullement"},
    "ru": {"не", "ни", "нет", "без", "нельзя", "никогда", "никто", "ничто"},
}

ATTRIBUTION_VERBS = {
    "en": ["said", "says", "stated", "claimed", "claims", "alleged", "reported", "confirmed", "denied",
           "announced", "admitted", "suggested", "according to", "insisted", "warned"],
    "fr": ["a déclaré", "déclare", "affirme", "a affirmé", "selon", "a annoncé", "a confirmé",
           "a démenti", "dément", "estime", "a reconnu", "prétend", "a indiqué"],
    "ru": ["заявил", "заявила", "сообщил", "сообщила", "по словам", "утверждает", "подтвердил",
           "подтвердила", "опроверг", "опровергла", "признал", "признала", "отметил", "отметила"],
}

TRACKING_PARAMS = ("utm_",)
TRACKING_EXACT = {"fbclid", "ysclid", "gclid", "yclid", "mc_eid", "igshid"}
REDIRECT_WRAPPERS = (
    ("google.", "/url"), ("l.facebook.com", "/l.php"), ("lm.facebook.com", "/l.php"),
    ("away.vk.com", "/away.php"), ("vk.com", "/away.php"), ("t.co", "/"), ("out.reddit.com", "/"),
    ("clck.ru", "/"), ("click.redditmail.com", "/"),
)


def normalize_ws(text):
    """Collapse whitespace runs to one space (no strip, so concatenation stays aligned)."""
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("\u00a0", " ").replace("\u2009", " ").replace("\u202f", " ")
    return re.sub(r"\s+", " ", text)


def strip_markup(text):
    if "<" in text and ">" in text and re.search(r"</?[a-zA-Z][^>]*>", text):
        return " ".join(block for block, _ in html_blocks(text))
    return text


def normalize_for_match(text):
    return normalize_ws(strip_markup(text)).strip()


def tokens(text):
    return re.findall(r"[\w’']+", (text or "").casefold(), re.UNICODE)


def negation_profile(text):
    """Count negation markers per language in ``text``."""
    counts = {"en": 0, "fr": 0, "ru": 0}
    for tok in tokens(text):
        tok = tok.replace("’", "'")
        if tok in NEGATIONS["en"] or tok.endswith("n't"):
            counts["en"] += 1
        if tok in NEGATIONS["fr"] or tok.startswith("n'"):
            counts["fr"] += 1
        if tok in NEGATIONS["ru"]:
            counts["ru"] += 1
    return counts


CONTRACTION_BASE = {"can't": "can", "won't": "will", "shan't": "shall", "cannot": "can"}


def strip_negations(text):
    """Token string with negation markers removed, so that a sentence and its
    negated twin compare equal ("has not confirmed" == "has confirmed",
    "n'a pas confirmé" == "a confirmé", "doesn't" == "does")."""
    out = []
    for tok in tokens(text):
        t = tok.replace("’", "'")
        if t in CONTRACTION_BASE:
            out.append(CONTRACTION_BASE[t])
        elif t.endswith("n't"):
            out.append(t[:-3])
        elif t.startswith("n'") and len(t) > 2:
            out.append(t[2:])
        elif t in NEGATIONS["en"] or t in NEGATIONS["fr"] or t in NEGATIONS["ru"]:
            continue
        else:
            out.append(t)
    return " ".join(out)


NUMBER_RE = re.compile(
    r"(?<![\w.])(?:\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|[-+]?\d{1,3}(?:[ \u00a0\u202f,]\d{3})+(?:[.,]\d+)?\s?%?"
    r"|[-+]?\d+(?:[.,]\d+)?\s?%?)(?![\w])"
)


def numbers(text):
    """Numbers, decimals, percentages and ISO dates, normalised for comparison."""
    out = []
    for raw in NUMBER_RE.findall(text or ""):
        value = raw.strip()
        if re.match(r"\d{4}-\d{2}-\d{2}", value):
            out.append(value)
            continue
        pct = value.endswith("%")
        core = value.rstrip("%").strip().replace("\u00a0", " ").replace("\u202f", " ")
        if re.match(r"^[-+]?\d{1,3}([ ,]\d{3})+([.,]\d+)?$", core):
            core = re.sub(r"[ ,](?=\d{3}\b)", "", core)
        core = core.replace(",", ".")
        out.append(core + ("%" if pct else ""))
    return out


def attribution_counts(text):
    low = (text or "").casefold()
    counts = {}
    for lang, verbs in ATTRIBUTION_VERBS.items():
        for verb in verbs:
            n = len(re.findall(r"(?<!\w)" + re.escape(verb) + r"(?!\w)", low))
            if n:
                counts[f"{lang}:{verb}"] = n
    return counts


def url_hygiene(url):
    """Return a list of problems with a URL (tracking parameters, redirect wrappers)."""
    problems = []
    try:
        parts = urlsplit(url)
    except ValueError:
        return ["unparseable URL"]
    if parts.scheme not in ("http", "https"):
        problems.append(f"non-http scheme: {parts.scheme or '(none)'}")
    for key, _ in parse_qsl(parts.query, keep_blank_values=True):
        lk = key.lower()
        if lk.startswith(TRACKING_PARAMS) or lk in TRACKING_EXACT:
            problems.append(f"tracking parameter: {key}")
    host = (parts.hostname or "").lower()
    for host_part, path_prefix in REDIRECT_WRAPPERS:
        if host_part.endswith("."):
            hit = ("." + host).find("." + host_part) >= 0
        else:
            hit = host == host_part or host.endswith("." + host_part)
        if hit and parts.path.startswith(path_prefix):
            problems.append(f"redirect wrapper: {host}{parts.path}")
            break
    return problems


__all__ = [
    "normalize_ws", "normalize_for_match", "strip_markup", "tokens", "negation_profile", "strip_negations",
    "numbers", "attribution_counts", "url_hygiene", "find_urls", "NEGATIONS",
]
