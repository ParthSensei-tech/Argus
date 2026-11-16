"""Deterministic core of the constraint-based minimal repair engine.

Stages implemented here (everything except LLM interaction):
  A. sentence-level segmentation of the canonical text (positions preserved)
  B. verification findings + APPROVED knowledge -> explicit HARD/SOFT constraint records
  D. CP-SAT selection over per-segment candidate options (hard = feasibility, soft = weighted cost)
  E. deterministic hard-constraint re-verification of the assembled repair
  F. diff hunks + per-change explanations

No policy content is invented in this module: every hard constraint traces to a finding and,
where one exists, to the cited approved knowledge item. Model calls live in app.services.repair_flow.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter

from ortools.sat.python import cp_model

from app.schemas.repair import ConstraintRecord, SegmentPlan
# `phrase` is a common local name in this module, so the helper is imported under a distinct name.
from app.services.prose import counted, phrase as plain_label
from app.services.terminology import contains_phrase, extract_prohibited_terms

# Soft-objective weights (deterministic; hard constraints are handled as feasibility, not weights).
W_EDIT = 400      # minimise edit distance from the original
W_WORD = 25       # minimise unnecessary word changes
W_TONE = 300      # preserve tone/style (token-overlap drift)
W_LEN = 200       # minimise sentence restructuring (length shift)
W_CTA_LOSS = 2500 # preserve a compliant call-to-action
W_TERM_LOSS = 1500  # preserve approved product names / terminology
W_REMOVAL = 900   # deleting a segment entirely is disruptive

CTA_PHRASES = [
    "get started", "sign up", "buy now", "shop now", "try now", "download today",
    "apply now", "join now", "learn more", "book now", "order today", "contact us",
]

_NUM_PHRASE_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:percent|%|million|billion|thousand|crore|lakh|m\b|bn\b|k\b)?",
    re.IGNORECASE,
)
_PROH_TERM_RE = re.compile(r"Prohibited term '([^']+)'")
_DISCLAIMER_RE = re.compile(r'required disclaimer[^"]*"([^"]+)"', re.IGNORECASE)
_REQ_TERM_RE = re.compile(r"Required term '([^']+)' is missing")
_PROPER_RE = re.compile(r"\b[A-Z][a-zA-Z]+(?: [A-Z][a-zA-Z]+)+\b")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def find_numeric_phrase(text: str | None) -> str | None:
    if not text:
        return None
    m = _NUM_PHRASE_RE.search(text)
    if not m:
        return None
    phrase = m.group(0).strip()
    return phrase or None


def approved_numeric_phrase(item: dict) -> str | None:
    """Machine-readable approved value from a FACT knowledge item, or None. Never guessed."""
    structured = item.get("structured") or {}
    for key in ("value", "approved_value", "figure", "number"):
        v = structured.get(key)
        if v is not None:
            s = str(v).strip()
            if s and find_numeric_phrase(s) == s:
                return s
    return find_numeric_phrase(item.get("body") or "")


def split_segments(text: str) -> list[dict]:
    """Sentence spans covering `text`; char_start/char_end bound the trimmed body so that
    replacing [char_start, char_end) round-trips the original document."""
    spans: list[tuple[int, int]] = []
    start = 0
    for m in re.finditer(r"[.!?]\s+|\n+|[.!?]$", text):
        spans.append((start, m.end()))
        start = m.end()
    if start < len(text) or not spans:
        spans.append((start, len(text)))
    segments: list[dict] = []
    for s, e in spans:
        body = text[s:e]
        if not body.strip():
            if segments:
                segments[-1]["char_end"] = e
            continue
        lead = len(body) - len(body.lstrip())
        trimmed = body.strip()
        segments.append({
            "index": len(segments),
            "text": trimmed,
            "char_start": s + lead,
            "char_end": s + lead + len(trimmed),
        })
    return segments


def segment_for_offset(segments: list[dict], offset: int | None) -> int | None:
    if offset is None:
        return None
    for seg in segments:
        if seg["char_start"] <= offset < seg["char_end"]:
            return seg["index"]
    return None


def segments_containing(segments: list[dict], phrase: str) -> list[int]:
    return [s["index"] for s in segments if phrase and contains_phrase(s["text"], phrase)]


def _locate_segments(segments: list[dict], phrase: str, char_start: int | None) -> list[int]:
    """Segments containing the phrase; falls back to the segment holding the finding offset
    (finding spans can cross sentence boundaries)."""
    return segments_containing(segments, phrase) or (
        [i] if (i := segment_for_offset(segments, char_start)) is not None else [])


_QUOTED_RE = re.compile(r"['\"‘“]([^'\"’“]{6,120})['\"’”]")


def _quoted_span(explanation: str, segments: list[dict]) -> str | None:
    """Some verification results quote the offending copy inline without persisting a span.
    Only phrases appearing verbatim inside the content are usable — quoted policy metadata
    ('No absolute guarantees.') fails that same test and is filtered out."""
    candidates = [m.group(1).strip() for m in _QUOTED_RE.finditer(explanation or "")
                  if segments_containing(segments, m.group(1).strip())]
    return max(candidates, key=len) if candidates else None


def detect_cta(segments: list[dict]) -> tuple[list[int], list[str]]:
    """Deterministic fallback CTA detection (used when the decomposition LLM gives nothing)."""
    idx, phrases = [], []
    for s in segments:
        for p in CTA_PHRASES:
            if contains_phrase(s["text"], p):
                idx.append(s["index"])
                if p not in phrases:
                    phrases.append(p)
                break
    return idx, phrases


def build_constraints(
    findings: list[dict],
    knowledge_by_id: dict[str, dict],
    segments: list[dict],
    cta_segment_indexes: list[int],
    cta_phrases: list[str],
    protected_terms: list[str],
) -> tuple[list[ConstraintRecord], list[str]]:
    """Stage B: convert verification results into explicit, machine-checkable constraints.

    Each finding dict: {id, status, severity, category, original_text, explanation,
    human_action_required, char_start, evidence: [{knowledge_item_id, relation, excerpt}]}.
    Each knowledge dict: {item_id, version, type, title, body, structured}.
    Returns (constraints, unresolved_notes).
    """
    constraints: list[ConstraintRecord] = []
    unresolved: list[str] = []

    def add(**kwargs) -> ConstraintRecord:
        c = ConstraintRecord(id=f"C{len(constraints) + 1}", category="HARD", **kwargs)
        constraints.append(c)
        return c

    def kref(k: dict | None) -> dict:
        if not k:
            return {}
        return {"item_id": k.get("item_id"), "version": k.get("version"),
                "type": k.get("type"), "title": k.get("title")}

    for f in findings:
        status, severity = f.get("status"), f.get("severity")
        if status in ("SUPPORTED", "NOT_APPLICABLE", "INFO") or severity == "INFORMATIONAL":
            continue
        expl = f.get("explanation") or ""
        cited = [knowledge_by_id[e["knowledge_item_id"]]
                 for e in f.get("evidence") or []
                 if e.get("knowledge_item_id") in knowledge_by_id]
        prohibited_items = [k for k in cited if k.get("type") == "PROHIBITED_TERM"]

        if prohibited_items or _PROH_TERM_RE.search(expl):
            pairs: list[tuple[str, dict | None]] = []
            for k in prohibited_items:
                for t in extract_prohibited_terms(k):
                    if any(t.lower() == p.lower() for p, _ in pairs):
                        continue
                    pairs.append((t, k))
            if not pairs:
                m = _PROH_TERM_RE.search(expl)
                if m:
                    pairs.append((m.group(1), None))
            for term, k in pairs:
                segs = segments_containing(segments, term)
                if not segs and not contains_phrase(" ".join(s["text"] for s in segments), term):
                    continue  # term not actually present anywhere: nothing to constrain
                add(kind="forbidden_term", severity="MAJOR", priority=2,
                    params={"term": term, "replacement": (k or {}).get("structured", {}).get("replacement")},
                    source_finding_id=f["id"], source_knowledge=kref(k),
                    segment_indexes=segs,
                    explanation=f"Prohibited terminology '{term}' must not remain in the repaired content.")
            continue

        if status in ("OUTDATED", "CONTRADICTED", "UNSUPPORTED") and any(k.get("type") == "FACT" for k in cited):
            fact = next(k for k in cited if k.get("type") == "FACT")
            stale = find_numeric_phrase(f.get("original_text"))
            approved = approved_numeric_phrase(fact)
            if stale and approved:
                add(kind="stale_figure", severity="MAJOR", priority=2,
                    params={"stale": stale, "approved": approved},
                    source_finding_id=f["id"], source_knowledge=kref(fact),
                    segment_indexes=segments_containing(segments, stale),
                    explanation=(f"The figure '{stale}' conflicts with approved fact "
                                 f"'{fact.get('title')}'; repaired content must not contain it."))
                add(kind="must_contain", severity="MAJOR", priority=2,
                    params={"phrase": approved, "action": None},
                    source_finding_id=f["id"], source_knowledge=kref(fact), segment_indexes=[],
                    explanation=(f"The approved fact value '{approved}' must appear where "
                                 f"'{stale}' was corrected."))
            elif f.get("original_text"):
                add(kind="unsupported_claim", severity="MAJOR", priority=2,
                    params={"phrase": f["original_text"]},
                    source_finding_id=f["id"], source_knowledge=kref(fact),
                    segment_indexes=_locate_segments(segments, f["original_text"], f.get("char_start")),
                    explanation="Claim conflicts with approved knowledge and must be removed or corrected.")
            else:
                unresolved.append(f"Finding {f['id']}: contradicted claim has no machine-readable approved "
                                  f"replacement; human input required ({expl[:160]})")
            continue

        if status == "UNSUPPORTED":
            if f.get("original_text"):
                add(kind="unsupported_claim", severity="MAJOR", priority=2,
                    params={"phrase": f["original_text"]},
                    source_finding_id=f["id"], source_knowledge=kref(cited[0] if cited else None),
                    segment_indexes=_locate_segments(segments, f["original_text"], f.get("char_start")),
                    explanation="Unsupported factual claim: must be removed or replaced with a supported statement.")
            else:
                unresolved.append(f"Finding {f['id']}: unsupported claim without a quoted span; human review required.")
            continue

        if status == "VIOLATION":
            dm = _DISCLAIMER_RE.search(expl)
            if dm:
                add(kind="must_contain", severity="MAJOR", priority=2,
                    params={"phrase": dm.group(1), "action": "append"},
                    source_finding_id=f["id"], source_knowledge=kref(cited[0] if cited else None),
                    segment_indexes=[],
                    explanation="Policy requires this disclaimer; it will be appended verbatim.")
                continue
            rm = _REQ_TERM_RE.search(expl)
            if rm:
                unresolved.append(f"Finding {f['id']}: required term '{rm.group(1)}' is missing; a machine "
                                  "insertion point cannot be established without risking meaning — human copy needed.")
                continue
            if f.get("original_text") and segment_for_offset(segments, f.get("char_start")) is not None:
                add(kind="must_change", severity="MINOR", priority=1,
                    params={}, source_finding_id=f["id"], source_knowledge=kref(cited[0] if cited else None),
                    segment_indexes=[segment_for_offset(segments, f.get("char_start"))],
                    explanation=(f"Policy violation must be addressed: {expl[:300]}"))
            elif f.get("original_text") and segments_containing(segments, f["original_text"]):
                add(kind="must_change", severity="MINOR", priority=1,
                    params={}, source_finding_id=f["id"], source_knowledge=kref(cited[0] if cited else None),
                    segment_indexes=segments_containing(segments, f["original_text"]),
                    explanation=(f"Policy violation must be addressed: {expl[:300]}"))
            else:
                span = _quoted_span(expl, segments)
                if not span:
                    unresolved.append(f"Finding {f['id']}: violation span not locatable in segmented text; "
                                      "human review required.")
                    continue
                seg_idx = segments_containing(segments, span)
                already = any(c.category == "HARD" and c.segment_indexes
                              and set(seg_idx) <= set(c.segment_indexes)
                              for c in constraints)
                if seg_idx and not already:
                    add(kind="must_change", severity="MINOR", priority=1,
                        params={"phrase": span}, source_finding_id=f["id"],
                        source_knowledge=kref(cited[0] if cited else None),
                        segment_indexes=seg_idx,
                        explanation=(f"Policy violation quoted in the verification result "
                                     f"('{span[:120]}'): {expl[:200]}"))
            continue

        if status in ("AMBIGUOUS", "HUMAN_CONFIRMATION_REQUIRED", "CONFLICT"):
            unresolved.append(f"Finding {f['id']} ({status}): {expl[:200]}")
            continue

        if f.get("original_text"):
            add(kind="must_change", severity="MINOR", priority=1, params={},
                source_finding_id=f["id"], source_knowledge=kref(cited[0] if cited else None),
                segment_indexes=segments_containing(segments, f["original_text"])
                or ([segment_for_offset(segments, f.get("char_start"))]
                    if segment_for_offset(segments, f.get("char_start")) is not None else []),
                explanation=f"Open finding requires at least a change in its segment: {expl[:200]}")

    constraints.extend(_soft_constraints(segments, cta_segment_indexes, cta_phrases, protected_terms))
    return constraints, unresolved


def _soft_constraints(segments: list[dict], cta_idx: list[int], cta_phrases: list[str],
                      protected_terms: list[str]) -> list[ConstraintRecord]:
    specs = [
        ("preserve_cta", W_CTA_LOSS, {"segment_indexes": cta_idx, "phrases": cta_phrases},
         "Preserve the original call-to-action wherever it is compliant."),
        ("minimize_edit_distance", W_EDIT, {},
         "Minimise character-level edit distance from the original text."),
        ("minimize_edits", W_WORD, {},
         "Minimise unnecessary word-level changes and sentence restructuring."),
        ("preserve_tone", W_TONE, {},
         "Preserve the original tone and writing style of each changed segment."),
        ("preserve_intent", W_LEN, {},
         "Preserve the communication intent; avoid structural drift in untouched content."),
        ("preserve_terminology", W_TERM_LOSS, {"terms": protected_terms},
         "Preserve approved product names and brand terminology present in the original."),
    ]
    out = []
    for n, (kind, weight, params, explanation) in enumerate(specs, start=1):
        out.append(ConstraintRecord(
            id=f"S{n}", category="SOFT", kind=kind, severity="MINOR", priority=weight,
            params=params, explanation=explanation))
    return out


def candidate_cost(original: str, candidate: str, *, is_cta: bool = False,
                   cta_phrases: tuple[str, ...] | list[str] = (),
                   protected_terms: tuple[str, ...] | list[str] = ()) -> dict:
    o, c = original.strip(), candidate.strip()
    to, tc = _tokens(o), _tokens(c)
    norm_edit = _edit_distance(o.lower(), c.lower()) / max(1, len(o))
    co, cc = Counter(to), Counter(tc)
    word_delta = sum((co - cc).values()) + sum((cc - co).values())
    so, sc = set(to), set(tc)
    jaccard = len(so & sc) / max(1, len(so | sc))
    len_shift = abs(len(c) - len(o)) / max(1, len(o))
    cta_lost = int(is_cta and not any(contains_phrase(c, p) for p in cta_phrases))
    terms_lost = sum(1 for t in protected_terms if contains_phrase(o, t) and not contains_phrase(c, t))
    costs = {
        "edit_distance": int(norm_edit * W_EDIT),
        "words_changed": int(word_delta * W_WORD),
        "tone_drift": int((1 - jaccard) * W_TONE),
        "length_shift": int(len_shift * W_LEN),
        "cta_loss": cta_lost * W_CTA_LOSS,
        "terminology_loss": terms_lost * W_TERM_LOSS,
    }
    costs["total"] = sum(costs.values())
    return costs


def screen_hard(text: str, hard_constraints: list[ConstraintRecord]) -> list[str]:
    """Constraint ids this candidate text violates (used for option feasibility)."""
    violations = []
    for c in hard_constraints:
        if c.kind == "forbidden_term" and contains_phrase(text, c.params.get("term", "")):
            violations.append(c.id)
        elif c.kind == "stale_figure" and contains_phrase(text, c.params.get("stale", "")):
            violations.append(c.id)
        elif c.kind == "unsupported_claim" and contains_phrase(text, c.params.get("phrase", "")):
            violations.append(c.id)
    return violations


def solve(plans: list[SegmentPlan], constraints: list[ConstraintRecord]) -> dict:
    """Stage D: CP-SAT over one-selected-option-per-affected-segment.

    Hard constraints are feasibility conditions; the objective minimises weighted soft costs.
    Single search worker + fixed model => deterministic, reproducible selection."""
    affected = [p for p in plans if p.options]
    for p in affected:
        if not any(o.hard_ok for o in p.options):
            return {"status": "NO_FEASIBLE_REPAIR", "solver": "CP-SAT",
                    "reason": (f"No candidate option satisfies the hard constraints "
                               f"{p.constraint_ids} for segment {p.index}: '{p.text[:120]}'")}
    model = cp_model.CpModel()
    x: dict[tuple[int, int], object] = {}
    by_idx = {p.index: p for p in affected}
    for p in affected:
        lits = []
        for j, o in enumerate(p.options):
            if not o.hard_ok:
                continue
            v = model.NewBoolVar(f"seg{p.index}_opt{j}")
            x[(p.index, j)] = v
            lits.append(v)
        model.AddExactlyOne(lits)

    for c in constraints:
        if c.category == "HARD" and c.kind == "must_contain" and not c.params.get("action"):
            phrase = c.params.get("phrase", "")
            containing = [v for (i, j), v in x.items()
                          if contains_phrase(by_idx[i].options[j].text, phrase)]
            if not containing:
                return {"status": "NO_FEASIBLE_REPAIR", "solver": "CP-SAT",
                        "reason": (f"No generated candidate can introduce required approved text "
                                   f"'{phrase}' (constraint {c.id}). Re-run with candidate regeneration "
                                   f"or provide the wording via human review.")}
            model.Add(sum(containing) >= 1)

    objective = sum(int(by_idx[i].options[j].cost_total) * v for (i, j), v in x.items())
    model.Minimize(objective)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 10
    solver.parameters.num_search_workers = 1  # bit-reproducible selection
    status = solver.Solve(model)
    if status == cp_model.INFEASIBLE:
        return {"status": "NO_FEASIBLE_REPAIR", "solver": "CP-SAT",
                "reason": "The hard constraint set is jointly unsatisfiable over the generated "
                          "candidates (conflicting constraints). No compliant repair could be "
                          "established; additional input or human review is required."}
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"status": "SOLVER_TIMEOUT", "solver": "CP-SAT",
                "reason": "CP-SAT could not establish feasibility within the time limit."}
    selections = {}
    for (i, j), v in x.items():
        if solver.Value(v):
            selections[str(i)] = j
    return {
        "status": "OPTIMAL" if status == cp_model.OPTIMAL else "FEASIBLE",
        "solver": "CP-SAT",
        "objective": solver.ObjectiveValue(),
        "optimal_bound": solver.BestObjectiveBound(),
        "selections": selections,
    }


def apply_selections(plans: list[SegmentPlan], solver_result: dict) -> None:
    for p in plans:
        if not p.options:
            continue
        j = solver_result.get("selections", {}).get(str(p.index))
        p.selected = j


def assemble(original: str, plans: list[SegmentPlan],
             constraints: list[ConstraintRecord]) -> tuple[str, list[str]]:
    """Build the repaired document; untouched segments stay byte-identical.
    Returns (repaired_text, appended_phrases)."""
    out = original
    appends = []
    changed = sorted((p for p in plans if p.selected is not None),
                     key=lambda p: p.char_start, reverse=True)
    for p in changed:
        option = p.options[p.selected]
        body = original[p.char_start:p.char_end]
        repl = option.text.strip()
        if repl:
            if body and body[-1] in ".!?" and repl[-1] not in ".!?":
                repl += "."
        out = out[:p.char_start] + repl + out[p.char_end:]
        if not repl:
            out = re.sub(r"[ \t]{2,}", " ", out)
            out = re.sub(r"\s+([.,!?;:])", r"\1", out)
    for c in constraints:
        if c.category == "HARD" and c.kind == "must_contain" and c.params.get("action") == "append":
            phrase = c.params.get("phrase", "")
            if phrase and not contains_phrase(out, phrase):
                base = out.rstrip()
                if base and base[-1] not in ".!?":
                    base += "."
                out = base + " " + phrase + ("" if phrase.endswith((".", "!", "?")) else ".")
                appends.append(phrase)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out, appends


def hard_verification(repaired: str, original: str, plans: list[SegmentPlan],
                      constraints: list[ConstraintRecord]) -> list[dict]:
    """Stage E deterministic half: re-check every hard constraint against the final text."""
    checks: list[dict] = []
    by_idx = {p.index: p for p in plans}
    for c in constraints:
        if c.category != "HARD":
            continue
        passed, detail = True, ""
        if c.kind == "forbidden_term":
            term = c.params.get("term", "")
            passed = not contains_phrase(repaired, term)
            detail = f"'{term}' {'removed' if passed else 'still present'}"
        elif c.kind == "stale_figure":
            stale = c.params.get("stale", "")
            passed = not contains_phrase(repaired, stale)
            detail = f"stale figure '{stale}' {'absent' if passed else 'still present'}"
        elif c.kind == "unsupported_claim":
            phrase = c.params.get("phrase", "")
            passed = not contains_phrase(repaired, phrase)
            detail = f"claim {'removed or replaced' if passed else 'still present verbatim'}"
        elif c.kind == "must_contain":
            phrase = c.params.get("phrase", "")
            passed = contains_phrase(repaired, phrase) or phrase.lower() in repaired.lower()
            detail = f"required text '{phrase[:80]}' {'present' if passed else 'missing'}"
        elif c.kind == "must_change":
            for i in c.segment_indexes:
                p = by_idx.get(i)
                if p is None or p.selected is None or p.options[p.selected].text.strip() == p.text.strip():
                    passed = False
                    detail = f"segment {i} was not changed"
                    break
            else:
                detail = "violation segment changed"
        checks.append({"constraint_id": c.id, "kind": c.kind, "passed": passed, "detail": detail,
                       "source_finding_id": c.source_finding_id,
                       "policy": (c.source_knowledge or {}).get("title"),
                       "explanation": c.explanation})
    untouched_ok, untouched_detail = integrity_check(original, repaired, plans)
    checks.append({"constraint_id": "INTEGRITY", "kind": "untouched_segments",
                   "passed": untouched_ok, "detail": untouched_detail,
                   "explanation": "Text outside the violation segments must survive the repair "
                                  "unchanged — proof that no unnecessary edits were made."})
    return checks


def integrity_check(original: str, repaired: str, plans: list[SegmentPlan]) -> tuple[bool, str]:
    """Every stretch of the original that no selected candidate rewrote must still appear,
    byte-identical, in the repaired document (whitespace-normalised by assemble())."""
    changed = sorted((p.char_start, p.char_end) for p in plans
                     if p.selected is not None
                     and p.options[p.selected].text.strip() != p.text.strip())
    kept, pos = [], 0
    for start, end in changed:
        chunk = original[pos:start].strip()
        if chunk:
            kept.append(chunk)
        pos = end
    if original[pos:].strip():
        kept.append(original[pos:].strip())
    cursor = 0
    for chunk in kept:
        idx = repaired.find(chunk, cursor)
        if idx == -1:
            return False, f"untouched text lost during repair: {chunk[:60]!r}"
        cursor = idx + len(chunk)
    if not kept:
        return True, "every sentence carried a finding, so all of them were eligible to change"
    return True, f"{counted(len(kept), 'untouched span')} preserved byte-identical"


def diff_hunks(original: str, repaired: str) -> list[dict]:
    a = original.split(" ")
    b = repaired.split(" ")
    hunks = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            hunks.append({"op": "equal", "text": " ".join(a[i1:i2])})
        else:
            hunks.append({"op": {"replace": "replace", "delete": "delete", "insert": "insert"}[op],
                          "original": " ".join(a[i1:i2]), "repaired": " ".join(b[j1:j2])})
    return hunks


def build_explanations(plans: list[SegmentPlan], constraints: list[ConstraintRecord],
                      findings_by_id: dict[str, dict], appends: list[str]) -> list[dict]:
    """Stage F: per-change records with constraint, policy and preference rationale."""
    by_constraint: dict[str, ConstraintRecord] = {c.id: c for c in constraints}
    out = []
    for p in sorted(plans, key=lambda q: q.index):
        if p.selected is None:
            continue
        option = p.options[p.selected]
        if option.source == "keep" and option.text.strip() == p.text.strip():
            continue
        cs = [by_constraint[cid] for cid in p.constraint_ids if cid in by_constraint]
        policy_refs, violations = [], []
        for c in cs:
            if c.source_knowledge:
                policy_refs.append(c.source_knowledge)
            if c.source_finding_id and c.source_finding_id in findings_by_id:
                fd = findings_by_id[c.source_finding_id]
                violations.append(f"{plain_label(fd.get('status'), 'Finding')}: {fd.get('explanation', '')[:200]}")
        alts = [o for k, o in enumerate(p.options) if k != p.selected and o.source != "keep" and o.hard_ok]
        why = "Only feasible option." if not alts else (
            "Lowest weighted soft-cost "
            f"({option.cost_total}) vs alternatives: "
            + "; ".join(f"'{o.text[:40]}…' ({o.cost_total})" for o in sorted(alts, key=lambda o: o.cost_total)[:2]))
        out.append({
            "segment_index": p.index,
            "original": p.text,
            "replaced_with": option.text,
            "constraint_ids": list(p.constraint_ids),
            "finding_ids": list(p.finding_ids),
            "policy_refs": policy_refs,
            "violations_addressed": violations,
            "rationale": option.rationale,
            "why_preferred": why,
            "option_source": option.source,
            "costs": option.costs,
        })
    for phrase in appends:
        out.append({"segment_index": -1, "original": "", "replaced_with": phrase,
                    "constraint_ids": [], "finding_ids": [], "policy_refs": [],
                    "violations_addressed": ["Required disclaimer appended verbatim."],
                    "rationale": "Policy-stipulated disclaimer added at document end.",
                    "why_preferred": "Verbatim required text; no editorial judgement involved.",
                    "option_source": "deterministic", "costs": {}})
    return out


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) > len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ai != b[j - 1]))
        prev = cur
    return prev[len(b)]


def extract_protected_terms(full_text: str, knowledge_items: list[dict]) -> list[str]:
    """Approved names present in the original that a repair should not drop."""
    out: list[str] = []
    for item in knowledge_items:
        if item.get("type") in ("TERM", "FACT") :
            t = (item.get("structured") or {}).get("term") or item.get("title", "")
            if t and contains_phrase(full_text, t) and t not in out:
                out.append(t)
    for m in _PROPER_RE.finditer(full_text):
        phrase = m.group(0)
        if phrase not in out and len(phrase) <= 60:
            out.append(phrase)
    return out[:20]
