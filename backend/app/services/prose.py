"""Small helpers for prose a human reads.

Stored values, API payloads and audit rows keep the raw enum codes; only display sentences are
sentence-cased and pluralised here, so the same copy never has to be rebuilt per service."""
from __future__ import annotations

_ACRONYMS = {"cto": "CTO", "ceo": "CEO", "cfo": "CFO", "coo": "COO", "vp": "VP", "roi": "ROI",
             "soc": "SOC", "qa": "QA", "it": "IT", "api": "API", "b2b": "B2B", "b2c": "B2C",
             "saas": "SaaS", "ocr": "OCR", "gmp": "GMP", "hcp": "HCP", "vlm": "VLM", "ai": "AI"}


def phrase(code: object, blank: str = "this category") -> str:
    """``TONE_TERMINOLOGY`` -> ``Tone terminology``. ``blank`` covers a missing value.

    Mirrors the frontend's sentence-case label helper so the same enum reads the same way
    wherever a person sees it."""
    if code is None or code == "":
        return blank
    words = [w for w in str(code).lower().replace("-", "_").split("_") if w]
    labelled = []
    for i, word in enumerate(words):
        if word in _ACRONYMS:
            labelled.append(_ACRONYMS[word])
        else:
            labelled.append(word.capitalize() if i == 0 else word)
    return " ".join(labelled)


def counted(n: int, singular: str, plural: str | None = None) -> str:
    """``3, 'finding'`` -> ``'3 findings'``; avoids the ``'finding(s)'`` look."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"
