"""Term extraction shared between Agent 4 (deterministic violations) and the repair engine.

Kept separate from agents so services never import agent modules."""
import re


def _fields(item) -> tuple[dict, str, str]:
    """Accept ORM rows, pydantic RetrievedItems, or plain dicts."""
    if isinstance(item, dict):
        return item.get("structured") or {}, item.get("title") or "", item.get("body") or ""
    return getattr(item, "structured", None) or {}, getattr(item, "title", "") or "", \
        getattr(item, "body", "") or ""


def extract_prohibited_terms(item) -> list[str]:
    """Terms prohibited by an APPROVED PROHIBITED_TERM knowledge item.

    Order: explicit structured.term, structured.prohibited_terms list, quoted phrases in
    title/body, then the title itself when short. Deterministic — never invented."""
    structured, title, body = _fields(item)
    terms = []
    if structured.get("term"):
        terms.append(str(structured["term"]))
    if isinstance(structured.get("prohibited_terms"), list):
        terms.extend(str(t) for t in structured["prohibited_terms"] if t)
    quoted = re.findall(r"['\"]([^'\"]{2,50})['\"]", f"{title} {body}")
    terms.extend(quoted)
    if not terms and len(title.strip()) <= 40:
        terms.append(title.strip())
    seen: set[str] = set()
    return [t.strip() for t in terms if t.strip() and not (t.lower() in seen or seen.add(t.lower()))]


def contains_phrase(text: str, phrase: str) -> bool:
    """Case-insensitive substring test with word boundaries only where the phrase edges are
    word characters — a phrase ending in punctuation ('…app.') still needs \\b on its start."""
    p = (phrase or "").strip()
    if not p or not text:
        return False
    lead = r"\b" if p[0].isalnum() or p[0] == "_" else ""
    tail = r"\b" if p[-1].isalnum() or p[-1] == "_" else ""
    return re.search(f"{lead}{re.escape(p)}{tail}", text, re.IGNORECASE) is not None
