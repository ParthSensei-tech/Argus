"""Text-matching primitives shared by retrieval and the claim sweep.

These live in one place on purpose: the claim agent cites an approved fact by matching the numbers
in it, and retrieval decides whether that fact is even in the agent's context. If the two use
different notions of "the same numeric claim", a fact can be fetched without ever being citable,
or cited from a row nobody fetched — both silent.
"""

import re

# Terminated with `(?!\w)`, not `\b`: "%" is not a word character, so a trailing `\b` only matches
# when a letter or digit follows the sign — which no real percentage does. With `\b`, text like
# "cuts onboarding by 80%" registered no numeric claim at all and was checked as if it had none.
NUMBER_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:%|percent|million|billion|users|customers|hours|days|years|x)(?!\w)",
    re.IGNORECASE,
)

# "80%" and "80 percent" are the same claim; "10 million users" and "10m users" are not something
# this product needs to distinguish when deciding whether an approved fact covers a sentence.
_UNIT_ALIASES = {
    "%": "%", "percent": "%", "pct": "%",
    "million": "million", "millions": "million", "m": "million",
    "billion": "billion", "billions": "billion", "b": "billion",
    "user": "user", "users": "user", "customer": "customer", "customers": "customer",
    "hour": "hour", "hours": "hour", "day": "day", "days": "day",
    "year": "year", "years": "year", "x": "multiple",
}

STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been before
    being below between both but by can could did do does doing down during each few for from
    further had has have having he her here hers herself him himself his how i if in into is it
    its itself just me more most my myself no nor not of off on once only or other our ours
    ourselves out over own s she should so some such t than that the their theirs them themselves
    then there these they this those through to too under until up very was we were what when
    where which while who whom why will with you your yours yourself yourselves""".split()
)


def numeric_claims(text: str) -> set[str]:
    """Numeric claims in `text`, canonicalised, e.g. {"80|%", "10|million"}.

    `findall` keeps the phrase as written, so "80 percent" and "80%" compare unequal; comparing
    canonical keys is what lets a fact phrased one way cover content phrased the other.
    """
    claims = set()
    for phrase in NUMBER_RE.findall(text):
        tokens = re.findall(r"\d[\d.,]*|[a-z%]+", phrase.strip().lower())
        if not tokens:
            continue
        value = tokens[0].replace(",", "").rstrip(".")
        unit = _UNIT_ALIASES.get(tokens[-1], tokens[-1]) if len(tokens) > 1 else ""
        claims.add(f"{value}|{unit}")
    return claims


def distinctive_tokens(text: str) -> set[str]:
    """Lowercased content words: long enough to mean something, not stopwords, not bare numbers."""
    words = {w for w in re.findall(r"[a-z0-9][a-z0-9'-]*", text.lower()) if len(w) > 3}
    return {w for w in words if w not in STOPWORDS and not w.isdigit()}
