"""Calibration and selective-prediction math for Argus verification categories.

Pure functions only - no database, no ORM, no model calls - so that calibration is computed
offline and never sits in the live verification request path.

METHOD - split conformal risk control, per verification category

score        s(case) in [0, 1]: a deterministic *nonconformity* score for one automated
             conclusion. Higher means the case looks less like the conclusions Argus has
             historically got right. It is built from observable evidence structure (cited
             supporting vs contradicting knowledge, ambiguity, staleness, scope match).
             The agent-reported ``confidence`` enters as one monotone term only; it is
             explicitly NOT treated as a calibrated probability.
calibration  the labelled examples where the automated conclusion matched the gold label
             form the score distribution of "correct" decisions. For a target risk alpha the
             decision threshold is the empirical quantile with rank k = ceil((1 - alpha)(n+1)).
decision     automate (ACCEPTED / REJECTED) only when s <= q_hat *and* every non-statistical
             gate passes; otherwise ABSTAINED.

WHAT THE METHOD DOES NOT GIVE
* No per-case guarantee. Under exchangeability between calibration examples and future
  cases, at most a fraction alpha of *automatically issued* decisions are expected to be
  wrong; that is a marginal statement over the case distribution.
* The bound is only as good as the labelled dataset. n < min_samples, a label-scarce or
  skewed category, or a distribution shift (new campaign, new provider model, edited rules)
  all break it - those situations are reported as INSUFFICIENT_DATA / UNCALIBRATED and the
  system abstains rather than presenting an unearned number.
* Gold labels come from reviewer judgement, which is itself imperfect, so the measured
  selective risk estimates *reviewer disagreement* error, not ground truth.
* Synthetic demonstration examples measure the mechanism, not real-world accuracy.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Annotated, Any, Sequence

from pydantic import TypeAdapter, ValidationError

from app.schemas.prediction import ClaimFeatures
from app.services.prose import counted, phrase

SCORE_VERSION = "argus-nonconformity-1"

# Weights are part of the score definition: changing one invalidates existing calibration
# runs, so SCORE_VERSION must be bumped together with them.
WEIGHTS = {
    "confidence": 0.30,      # scaled (1 - agent confidence); uncalibrated input, ranked only
    "uncited_clearance": 0.25,  # "no violation" asserted with nothing supporting it
    "conflict": 0.25,        # supporting and contradicting citations on the same claim
    "unvalidated_citation": 0.15,  # evidence that cites no knowledge item/version
    "scope_mismatch": 0.10,  # rule applied outside the channel/audience it was approved for
    "ambiguous": 0.20,       # AMBIGUOUS / HUMAN_CONFIRMATION_REQUIRED status
    "stale": 0.20,           # finding or citation state is STALE/RETRACTED/SUPERSEDED
}

GATE_REASONS = {
    "OUT_OF_SCOPE": "the category has no validated calibration dataset",
    "NOT_CALIBRATED": "no usable calibration run for this category",
    "CRITICAL_RISK": "critical findings keep the existing human approval requirement",
    "ESCALATED_BY_ADJUDICATION": "an agent already flagged mandatory human action",
    "CONFLICT_UNRESOLVED": "adjudication left an unresolved conflict between rules",
    "STATE_STALE": "the underlying finding is not in ACTIVE state",
    "AGENT_FAILED": "a verification agent did not complete, so no conclusion is trustworthy",
}

# Categories the selective predictor is allowed to automate. Anything else abstains as
# OUT_OF_SCOPE until a labelled dataset exists for it.
SUPPORTED_CATEGORIES = ("FACTUAL_CLAIM", "BRAND_POLICY", "TONE_TERMINOLOGY")

CONFORMAL_METHOD = (
    "split conformal quantile of the evidence-structure nonconformity score, fitted per "
    "verification category from labelled examples; threshold rank k = ceil((1 - alpha)(n + 1))"
)

METHOD_NOTES = (
    "Nonconformity is a deterministic function of observable evidence structure, not an LLM "
    "probability; agent confidence enters as one monotone ranked term only.",
    "Any marginal risk statement holds only between the calibration examples and future cases "
    "under exchangeability. It is not a guarantee that an individual decision is correct.",
    "Thresholds fitted from fewer examples than the configured minimum, or from a distribution "
    "that has shifted, are reported as insufficient data and every case abstains.",
    "Gold labels come from reviewer judgement, so measured selective risk estimates reviewer "
    "disagreement rather than ground truth.",
    "Demonstration examples validate the mechanism only and are excluded from calibration unless "
    "explicitly included; they must never be read as production accuracy.",
    "Critical-severity findings and conclusions already escalated for human action are gated "
    "before the statistical test, so no threshold can automate them.",
)

VIOLATION_STATUSES = ("CONTRADICTED", "VIOLATION", "UNSUPPORTED", "OUTDATED")
AMBIGUOUS_STATUSES = ("AMBIGUOUS", "HUMAN_CONFIRMATION_REQUIRED")


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def predicted_label(status: str | None) -> str:
    """What the pipeline is asserting about this claim: a violation, or clearance of it."""
    return "VIOLATION" if (status or "").upper() in VIOLATION_STATUSES else "CLEARED"


def field_adapter(field_name: str) -> TypeAdapter:
    """A validator for one feature field, constraints and all.

    ``FieldInfo.annotation`` alone is just ``int`` or ``str`` — the ge/le/max_length bounds live in
    ``FieldInfo.metadata`` — so an adapter built from the annotation would let a negative count
    through and then blow up when the model itself validated it.
    """
    adapter = _ADAPTERS.get(field_name)
    if adapter is None:
        info = ClaimFeatures.model_fields[field_name]
        adapter = TypeAdapter(Annotated[tuple([info.annotation, *info.metadata])]
                              if info.metadata else info.annotation)
        _ADAPTERS[field_name] = adapter
    return adapter


_ADAPTERS: dict[str, TypeAdapter] = {}


def features(case: Any) -> ClaimFeatures:
    """Parse every field of ``case`` that validates and default the rest.

    For read paths that re-score features already in the database, where a value written by an
    older build must not turn a reviewer's resolution into a 500. Defaulting is the conservative
    direction: an unreported confidence scores as zero confidence, which raises nonconformity and
    pushes the case toward abstention. The strict validator stays in force at the API boundary.
    """
    if isinstance(case, ClaimFeatures):
        return case
    raw = dict(case) if isinstance(case, Mapping) else {}
    clean: dict[str, Any] = {}
    for name in ClaimFeatures.model_fields:
        if name not in raw:
            continue
        try:
            clean[name] = field_adapter(name).validate_python(raw[name])
        except ValidationError:
            continue
    return ClaimFeatures(**clean)


def score_value(value: Any) -> float | None:
    """Read a stored or derived nonconformity score back: finite and in [0, 1], else None.

    The column is a Float, but SQLite will store anything in it and a NaN in a quantile silently
    moves the threshold, so an unreadable score is dropped and counted rather than trusted.
    """
    try:
        s = float(value)
    except (TypeError, ValueError):
        return None
    return clamp01(s) if math.isfinite(s) else None


def score_case(case: ClaimFeatures | Mapping) -> float:
    """Deterministic nonconformity score for one automated conclusion.

    Accepts a :class:`ClaimFeatures` or any mapping shaped like one (see that model for the
    recognised keys); unrecognised or unparseable values fall back to their defaults.
    """
    f = features(case)
    status = (f.status or "").upper()
    label = f.predicted_label or predicted_label(status)
    s = WEIGHTS["confidence"] * (1.0 - clamp01(f.confidence))
    if label == "CLEARED" and not f.supporting:
        s += WEIGHTS["uncited_clearance"]
    if f.supporting and f.contradicting:
        s += WEIGHTS["conflict"]
    if f.unvalidated_citation:
        s += WEIGHTS["unvalidated_citation"]
    if f.scope_matched is False:
        s += WEIGHTS["scope_mismatch"]
    if f.ambiguous or status in AMBIGUOUS_STATUSES:
        s += WEIGHTS["ambiguous"]
    if f.stale:
        s += WEIGHTS["stale"]
    return round(clamp01(s), 4)


def conformal_quantile(scores: Sequence[float], alpha: float) -> float | None:
    """Empirical split-conformal quantile at level 1 - alpha. None when there are no scores."""
    ordered = sorted(scores)
    n = len(ordered)
    if n == 0 or not (0.0 < alpha < 1.0):
        return None
    k = math.ceil((1.0 - alpha) * (n + 1))
    return ordered[min(k, n) - 1]


def calibrate(examples: Sequence[dict], *, alpha: float = 0.10, min_samples: int = 20,
              threshold_margin: float = 0.0, category: str = "") -> dict:
    """Fit a per-category decision threshold from labelled examples.

    Each example needs ``score`` (nonconformity of the automated conclusion) and ``correct``
    (True/False against the gold label, or None when unlabelled). Deliberately conservative:
    a run that cannot be supported by data returns status=INSUFFICIENT_DATA with no threshold,
    and the caller must then abstain. An example whose score cannot be read is excluded and
    counted, so one corrupt row cannot fail the whole run.
    """
    usable: list[dict] = []
    quarantined = 0
    for e in examples:
        score = score_value(e.get("score"))
        if score is None:
            quarantined += 1
            continue
        usable.append({"score": score, "correct": e.get("correct")})
    labelled = [e for e in usable if e["correct"] is not None]
    correct_scores = [e["score"] for e in labelled if e["correct"] is True]
    out = {
        "category": category,
        "method": "split_conformal_quantile",
        "score_version": SCORE_VERSION,
        "alpha": alpha,
        "min_samples": min_samples,
        "threshold_margin": threshold_margin,
        "n_examples": len(usable),
        "n_labelled": len(labelled),
        "n_correct": len(correct_scores),
        "n_quarantined": quarantined,
        "threshold": None,
        "status": "INSUFFICIENT_DATA",
        "coverage": None,
        "selective_risk": None,
        "curve": [],
        "weights": dict(WEIGHTS),
    }
    if len(correct_scores) < min_samples:
        # The caller is always about one category, so the sentence does not name it: naming it here
        # produced "Brand policy stayed uncalibrated: ... for brand policy" on screen.
        out["detail"] = (f"Not enough data to fit a threshold: "
                         f"{counted(len(correct_scores), 'correctly labelled example')} "
                         f"of the {min_samples} required.")
        return out

    q = conformal_quantile(correct_scores, alpha)
    threshold = round(clamp01(q - abs(threshold_margin)), 4)
    metrics = measure(usable, threshold)
    out.update({"threshold": threshold, "status": "VALID", "coverage": metrics["coverage"],
                "selective_risk": metrics["selective_risk"],
                "curve": risk_coverage_curve(usable)})
    return out


def measure(rows: Sequence[dict], threshold: float | None) -> dict:
    """Coverage / abstention / selective-risk of one decision rule over scored cases.

    ``rows`` items carry ``score`` and optionally ``correct`` (None = no label yet). Selective
    risk is reported as None - never as 0 - when no automatically decided case has a label.
    A row with an unreadable score counts as abstained, never as automated.
    """
    eligible = len(rows)
    automated = [r for r in rows
                 if threshold is not None and (s := score_value(r.get("score"))) is not None
                 and s <= threshold]
    labelled_auto = [r for r in automated if r.get("correct") is not None]
    errors = [r for r in labelled_auto if r.get("correct") is False]
    return {
        "evaluated": eligible,
        "automated": len(automated),
        "abstained": eligible - len(automated),
        "coverage": round(len(automated) / eligible, 4) if eligible else None,
        "abstention_rate": round(1 - (len(automated) / eligible), 4) if eligible else None,
        "labelled_automated": len(labelled_auto),
        "errors_on_automated": len(errors),
        "selective_risk": (round(len(errors) / len(labelled_auto), 4) if labelled_auto else None),
    }


def risk_coverage_curve(rows: Sequence[dict]) -> list[dict]:
    """Selective risk against coverage as the threshold moves, over the given scored cases."""
    scored = [{"score": score_value(r["score"]), "correct": r.get("correct")} for r in rows]
    scored = [r for r in scored if r["score"] is not None]
    if not scored:
        return []
    candidates = sorted({r["score"] for r in scored} | {0.0, 1.0})
    return [measure(scored, t) | {"threshold": round(t, 4)} for t in candidates]


def decide(case: ClaimFeatures | Mapping, *, category: str, calibration: dict | None,
           supported_categories: Sequence[str] = SUPPORTED_CATEGORIES) -> dict:
    """The selective-prediction decision itself: gates first, then the calibrated threshold.

    ``case`` is the same input accepted by :func:`score_case` (a :class:`ClaimFeatures` or a
    mapping shaped like one). Returns outcome, whether it is calibrated, the score, the threshold
    and the reasons.
    """
    f = features(case)
    score = score_case(f)
    reasons: list[str] = []
    gates: list[str] = []
    cal = calibration or {}
    # The threshold comes from a stored run row, so it is read through the same guard as any other
    # persisted number: a value that is not a finite score cannot license automating anything.
    threshold = score_value(cal.get("threshold"))
    calibrated = bool(threshold is not None and cal.get("status") == "VALID"
                      and cal.get("score_version", SCORE_VERSION) == SCORE_VERSION)

    if category not in supported_categories:
        gates.append("OUT_OF_SCOPE")
        # An out-of-scope conclusion is never presented as a calibrated result, even if a
        # threshold happens to exist for that category: it has not been validated for automation.
        calibrated = False
    elif not calibrated:
        gates.append("NOT_CALIBRATED")
    if (f.severity or "").upper() == "CRITICAL":
        gates.append("CRITICAL_RISK")
    if f.human_action_required:
        gates.append("ESCALATED_BY_ADJUDICATION")
    if f.conflict_unresolved:
        gates.append("CONFLICT_UNRESOLVED")
    if f.agent_failed:
        gates.append("AGENT_FAILED")
    if (f.state or "ACTIVE").upper() != "ACTIVE":
        gates.append("STATE_STALE")

    outcome = "ABSTAINED"
    if not gates:
        if score <= threshold:
            outcome = "REJECTED" if f.predicted_label == "VIOLATION" else "ACCEPTED"
        else:
            reasons.append(
                f"evidence score {score:.3f} exceeds the calibrated ceiling "
                f"{float(threshold):.3f} for {phrase(category)} at error rate "
                f"alpha={cal.get('alpha')}")
            outcome = "ABSTAINED"
    for g in gates:
        reasons.append(f"{phrase(g)} — {GATE_REASONS[g]}")

    return {
        "outcome": outcome,
        "calibrated": calibrated,
        "score": score,
        "threshold": threshold,
        "alpha": cal.get("alpha"),
        "gates": gates,
        "reasons": reasons,
        "category": category,
        "predicted_label": f.predicted_label or predicted_label(f.status),
        "calibration_run_id": cal.get("run_id") if calibrated else None,
        "score_version": SCORE_VERSION,
    }
