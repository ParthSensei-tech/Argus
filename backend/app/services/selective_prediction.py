"""Selective prediction over the conclusions the seven-agent pipeline already produced.

Runs after Agent 6/7 have persisted findings (orchestrator) and never re-judges content
itself: it reads the finding, the evidence it cited and the active calibration run for that
category, then issues ACCEPTED / REJECTED / ABSTAINED and stores the reasoning. Thresholds
come from offline calibration (services/calibration.py); nothing here fits a model.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Sequence

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.content import ContentItem, ContentVersion
from app.models.identity import utcnow
from app.models.knowledge import KnowledgeItem
from app.models.prediction import CalibrationRun, EvaluationExample, PredictionDecision
from app.models.review import EvidenceReference, Review, ReviewFinding
from app.schemas.prediction import ClaimFeatures
from app.services import calibration
from app.services.prose import counted, phrase

settings = get_settings()

# Reviewer action -> what the human says the truth of the claim was.
GOLD_FROM_ACTION = {
    "FINDING_UPHELD": "VIOLATION",
    "FINDING_OVERTURNED": "CLEARED",
    "EVIDENCE_REQUESTED": "INSUFFICIENT_EVIDENCE",
}


def scope_mismatch(item_scope: dict, context: dict) -> bool:
    """True only when a rule declares a scope the content demonstrably falls outside."""
    declared = {str(k).lower(): v for k, v in (item_scope or {}).items()
                if isinstance(v, (list, tuple, str))}
    for key, allowed in declared.items():
        allowed_list = list(allowed) if isinstance(allowed, (list, tuple)) else [allowed]
        actual = context.get(key)
        if actual and allowed_list and str(actual).lower() not in [str(a).lower() for a in allowed_list]:
            return True
    return False


def content_context(db: Session, review: Review) -> dict:
    """The content metadata that knowledge-item scopes are matched against."""
    version = db.get(ContentVersion, review.content_version_id)
    item = db.get(ContentItem, version.content_id) if version else None
    if not item:
        return {}
    return {"channel": item.channel, "audience": item.audience, "content_type": item.content_type,
            "campaign": item.campaign}


def evidence_profile(db: Session, finding: ReviewFinding | None, context: dict) -> dict:
    """Classify the finding's own citations into supporting / conflicting / gaps. No new
    judgement is made about the content - only about what the evidence can carry."""
    supporting: list[dict] = []
    conflicting: list[dict] = []
    gaps: list[str] = []
    unvalidated = 0
    rows = (db.query(EvidenceReference).filter(EvidenceReference.finding_id == finding.id).all()
            if finding else [])
    for e in rows:
        item = db.get(KnowledgeItem, e.knowledge_item_id) if e.knowledge_item_id else None
        entry = {"knowledge_item_id": str(e.knowledge_item_id) if e.knowledge_item_id else None,
                 "version": e.knowledge_version, "excerpt": (e.excerpt or "")[:280],
                 "relation": e.relation, "title": item.title if item else None,
                 "type": item.type if item else None, "status": item.status if item else "UNCITED"}
        if not item:
            unvalidated += 1
            gaps.append("cites evidence that is not an approved knowledge item")
        elif item.status != "APPROVED":
            unvalidated += 1
            gaps.append(f"cited '{item.title}' is {phrase(item.status)}, not approved")
        else:
            if e.knowledge_version and e.knowledge_version < item.current_version:
                gaps.append(f"cited v{e.knowledge_version} of '{item.title}' is superseded by "
                            f"v{item.current_version}")
            if scope_mismatch(item.scope, context):
                gaps.append(f"'{item.title}' scope does not cover this content")
        if e.relation == "CONTRADICTS":
            conflicting.append(entry)
        else:
            supporting.append(entry)
    approved = [x for x in supporting if x.get("status") == "APPROVED"]
    contradicted = [x for x in conflicting if x.get("status") == "APPROVED"]
    return {"supporting": approved, "conflicting": contradicted,
            "context": [x for x in supporting if x.get("relation") == "CONTEXT"],
            "gaps": sorted(set(gaps)), "unvalidated": unvalidated}


def case_features(finding: ReviewFinding | None, profile: dict, *,
                  conflict_unresolved: bool = False) -> dict:
    """The exact, reproducible inputs of the nonconformity score for one conclusion.

    Built through :class:`ClaimFeatures` and dumped, so what is persisted on the decision is
    precisely what the score function read — including a confidence clamped into the range the
    scorer accepts, rather than whatever a provider put in that field.
    """
    if finding is None:  # nothing flagged: the claim under test is "this content is clean"
        return ClaimFeatures(predicted_label="CLEARED", confidence=1.0, status="NOT_APPLICABLE",
                             severity="INFORMATIONAL").model_dump()
    approved_conflict = bool(profile["supporting"]) and bool(profile["conflicting"])
    return ClaimFeatures(
        predicted_label=calibration.predicted_label(finding.status),
        status=finding.status or "",
        severity=finding.severity or "",
        state=finding.state or "ACTIVE",
        confidence=calibration.clamp01(float(finding.confidence or 0.0)),
        supporting=len(profile["supporting"]),
        contradicting=len(profile["conflicting"]),
        unvalidated_citation=profile["unvalidated"],
        scope_matched=not any("scope does not cover" in g for g in profile["gaps"]),
        ambiguous=finding.status in calibration.AMBIGUOUS_STATUSES,
        stale=finding.state != "ACTIVE",
        human_action_required=bool(finding.human_action_required),
        conflict=approved_conflict,
        # Approved evidence pointing both ways on a MAJOR/CRITICAL claim is a decision criterion
        # Argus never automates; on lesser severities it only raises the nonconformity score.
        conflict_unresolved=(approved_conflict and finding.severity in ("MAJOR", "CRITICAL"))
        or conflict_unresolved,
    ).model_dump()


def active_calibration(db: Session, org_id: uuid.UUID, category: str) -> dict | None:
    run = (db.query(CalibrationRun)
           .filter(CalibrationRun.org_id == org_id, CalibrationRun.category == category,
                   CalibrationRun.active.is_(True),
                   CalibrationRun.score_version == calibration.SCORE_VERSION).first())
    if not run:
        return None
    return {"run_id": run.id, "version": run.version, "status": run.status,
            "threshold": run.threshold, "alpha": run.alpha, "score_version": run.score_version,
            "coverage": run.coverage, "selective_risk": run.selective_risk,
            "n_examples": run.n_examples, "n_labelled": run.n_labelled, "n_correct": run.n_correct,
            "min_samples": run.min_samples, "dataset_version": run.dataset_version,
            "dataset_hash": run.dataset_hash}


def explain(out: dict, finding: ReviewFinding | None, profile: dict, cal: dict | None) -> str:
    """One-paragraph account of the outcome, assembled only from recorded reasons and gates."""
    category = phrase(out["category"])
    if out["outcome"] == "ACCEPTED":
        # A review-level clearance prediction has no per-claim citations at all, so "backed by
        # 0 approved citations" would describe the opposite of what happened.
        basis = (f"this claim is backed by {counted(len(profile['supporting']), 'approved citation')}"
                 if profile["supporting"] else "the verification stages flagged no violation")
        head = f"Cleared automatically: {basis} under {category}."
    elif out["outcome"] == "REJECTED":
        basis = ("contradicted by " + counted(len(profile["conflicting"]), "approved rule")
                 if profile["conflicting"] else "left without an approved rule that supports it")
        head = (f"Automated violation: this claim is {basis} under {category}, "
                f"with no reviewer escalation attached.")
    else:
        head = "Argus will not automate this conclusion."
    if out["outcome"] == "ABSTAINED" and out["calibrated"] and not out["gates"]:
        # Only what is actually recorded is named: a sentence about "run None" reads as a bug.
        facts = [f"alpha={out['alpha']}" if out["alpha"] is not None else None,
                 (cal or {}).get("version"),
                 f"coverage {(cal or {}).get('coverage')}"
                 if (cal or {}).get("coverage") is not None else None]
        facts = [f for f in facts if f]
        head += (f" Score {out['score']:.3f} is above the calibrated ceiling "
                 f"{float(out['threshold']):.3f}"
                 + (f" ({', '.join(facts)})" if facts else "") + ".")
    if not out["calibrated"] and not out["gates"]:
        head += " This category has no fitted threshold yet, so the result is uncalibrated."
    if profile["gaps"]:
        head += " Evidence gaps: " + "; ".join(profile["gaps"][:4]) + "."
    if out["gates"]:
        head += " Blocked because " + "; ".join(
            calibration.GATE_REASONS.get(g, phrase(g)) for g in out["gates"]) + "."
    return head


def decide_case(db: Session, org_id: uuid.UUID, category: str, case: dict, profile: dict,
                finding: ReviewFinding | None) -> dict:
    cal = active_calibration(db, org_id, category)
    cal = dict(cal or {})
    cal.setdefault("coverage", None)
    out = calibration.decide(case, category=category, calibration=cal or None,
                             supported_categories=settings.selective_categories)
    out["explanation"] = explain(out, finding, profile, cal)
    out["calibration"] = cal or None
    return out


def evaluate_finding(db: Session, review: Review, finding: ReviewFinding, *, context: dict,
                     conflict_unresolved: bool = False) -> PredictionDecision:
    """Score one persisted finding against its category's calibrated ceiling and store the result."""
    profile = evidence_profile(db, finding, context)
    case = case_features(finding, profile, conflict_unresolved=conflict_unresolved)
    out = decide_case(db, review.org_id, finding.category, case, profile, finding)
    row = PredictionDecision(
        org_id=review.org_id, review_id=review.id, finding_id=finding.id,
        category=finding.category, predicted_label=out["predicted_label"], outcome=out["outcome"],
        calibrated=out["calibrated"], score=out["score"], threshold=out["threshold"],
        alpha=out["alpha"], score_version=out["score_version"], gates=out["gates"],
        reasons=out["reasons"], evidence=profile, features=case, explanation=out["explanation"],
        calibration_run_id=out["calibration_run_id"],
        calibration_version=(out["calibration"] or {}).get("version", "") if out["calibrated"] else "")
    db.add(row)
    db.flush()
    return row


def evaluate_review(db: Session, review: Review) -> list[PredictionDecision]:
    """One decision per ACTIVE finding, plus the review-level clearance prediction when nothing
    was flagged. Idempotent per finding so a re-run never stacks duplicate predictions."""
    live = {d.finding_id for d in db.query(PredictionDecision)
            .filter(PredictionDecision.review_id == review.id,
                    PredictionDecision.state == "ACTIVE").all()}
    findings = (db.query(ReviewFinding)
                .filter(ReviewFinding.review_id == review.id, ReviewFinding.state == "ACTIVE").all())
    context = content_context(db, review)
    made: list[PredictionDecision] = []
    for f in findings:
        if f.id not in live:
            made.append(evaluate_finding(db, review, f, context=context))
    if not findings and None not in live:
        # The gap belongs in the profile before it is explained: the sentence and the stored
        # evidence are read side by side, so they must be built from the same object.
        profile = {"supporting": [], "conflicting": [], "context": [], "unvalidated": 0,
                   "gaps": ["overall clearance is not backed by any per-claim citation"]}
        case = case_features(None, profile)
        out = decide_case(db, review.org_id, "BRAND_POLICY", case, profile, None)
        row = PredictionDecision(
            org_id=review.org_id, review_id=review.id, finding_id=None, category="BRAND_POLICY",
            predicted_label="CLEARED", outcome=out["outcome"], calibrated=out["calibrated"],
            score=out["score"], threshold=out["threshold"], alpha=out["alpha"],
            score_version=out["score_version"], gates=out["gates"], reasons=out["reasons"],
            evidence=profile,
            features=case, calibration_run_id=out["calibration_run_id"],
            calibration_version=(out["calibration"] or {}).get("version", "") if out["calibrated"] else "",
            explanation=out["explanation"] or "No finding was flagged by the verification agents.")
        db.add(row)
        db.flush()
        made.append(row)
    return made


def correctness(example: EvaluationExample) -> bool | None:
    """Would automating this example have agreed with the gold label? None = unlabelled.

    A gold of AMBIGUOUS / INSUFFICIENT_EVIDENCE means no confident conclusion exists, so any
    automated decision on it counts as an error - deliberately the conservative reading."""
    if example.gold_label in ("AMBIGUOUS", "INSUFFICIENT_EVIDENCE"):
        return False
    if example.predicted_label not in ("VIOLATION", "CLEARED"):
        return None
    return example.predicted_label == example.gold_label


def dataset_hash(examples: list[EvaluationExample]) -> str:
    """A fingerprint of exactly the rows a run was fitted from.

    Scores pass through :func:`calibration.score_value` first: the hash is part of the run's
    provenance, so it must be valid JSON for anyone re-deriving it, and an unreadable score is
    recorded as null rather than as whatever the column happened to hold."""
    body = json.dumps([{"id": str(e.id), "category": e.category, "predicted": e.predicted_label,
                        "gold": e.gold_label, "score": calibration.score_value(e.score),
                        "v": e.score_version}
                       for e in sorted(examples, key=lambda x: str(x.id))], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def run_calibration(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, category: str, *,
                    alpha: float | None = None, min_samples: int | None = None,
                    threshold_margin: float | None = None, dataset_version: str | None = None,
                    include_demo: bool = False) -> CalibrationRun:
    """Offline conformal fit over one category's labelled examples, recorded with the dataset
    hash, counts, config and risk/coverage curve that produced it."""
    rows_q = (db.query(EvaluationExample)
              .filter(EvaluationExample.org_id == org_id, EvaluationExample.category == category,
                      EvaluationExample.active.is_(True),
                      EvaluationExample.score_version == calibration.SCORE_VERSION))
    if dataset_version:
        rows_q = rows_q.filter(EvaluationExample.dataset_version == dataset_version)
    examples = list(rows_q.all())
    if not include_demo:
        examples = [e for e in examples if e.source != "DEMO"]
    # An example whose stored score cannot be read is excluded and counted instead of failing the
    # run: one corrupt row must not make the whole calibration endpoint unusable, and silently
    # treating it as a score of zero would fit a threshold on data that does not exist.
    kept: list[EvaluationExample] = []
    scored: list[dict] = []
    for e in examples:
        score = calibration.score_value(e.score)
        if score is None:
            continue
        kept.append(e)
        scored.append({"score": score, "correct": correctness(e)})
    quarantined = len(examples) - len(kept)
    fit = calibration.calibrate(scored,
                                alpha=alpha if alpha is not None else settings.SELECTIVE_ALPHA,
                                min_samples=min_samples or settings.SELECTIVE_MIN_SAMPLES,
                                threshold_margin=(threshold_margin if threshold_margin is not None
                                                  else settings.SELECTIVE_THRESHOLD_MARGIN),
                                category=category)
    if quarantined:
        fit["detail"] = " ".join(x for x in (
            f"Excluded from this fit: {counted(quarantined, 'example')} whose recorded score is not "
            "a number. Re-create them from their recorded features.",
            fit.get("detail", "")) if x)
    prior = db.query(CalibrationRun).filter(CalibrationRun.org_id == org_id,
                                           CalibrationRun.category == category)
    version = f"{category.lower()}-{prior.count() + 1:03d}"
    for prev in prior.filter(CalibrationRun.active.is_(True)).all():
        prev.active = False
    run = CalibrationRun(
        org_id=org_id, category=category, version=version, method=fit["method"], status=fit["status"],
        alpha=fit["alpha"], min_samples=fit["min_samples"], threshold_margin=fit["threshold_margin"],
        threshold=fit["threshold"], score_version=fit["score_version"], n_examples=fit["n_examples"],
        n_labelled=fit["n_labelled"], n_correct=fit["n_correct"],
        n_demo=len([e for e in kept if e.source == "DEMO"]),
        n_real=len([e for e in kept if e.source != "DEMO"]),
        dataset_version=dataset_version or (",".join(sorted({e.dataset_version for e in kept})) or "1"),
        dataset_hash=dataset_hash(kept), coverage=fit["coverage"],
        selective_risk=fit["selective_risk"], curve=fit["curve"], weights=fit["weights"],
        config={"alpha": fit["alpha"], "min_samples": fit["min_samples"],
                "threshold_margin": fit["threshold_margin"], "method": fit["method"],
                "score_version": fit["score_version"], "include_demo": include_demo,
                "category": category, "n_quarantined": quarantined,
                "n_requested": len(examples)},
        detail=fit.get("detail", ""), active=fit["status"] == "VALID", created_by=user_id)
    db.add(run)
    db.flush()
    return run


def resolve(db: Session, decision: PredictionDecision, *, actor_id: uuid.UUID, action: str,
            reason: str = "") -> PredictionDecision:
    """Reviewer resolution. Writes only the human columns, then records the labelled outcome as a
    real evaluation example so later calibrations learn from it without rewriting history."""
    decision.human_action = action
    decision.human_gold_label = GOLD_FROM_ACTION[action]
    # An abstention made no automated call, so there is nothing to agree or disagree with: scoring a
    # reviewer's judgement against it would turn a withheld decision into a fabricated error rate.
    decision.human_agreement = None if decision.outcome == "ABSTAINED" else (
        "CORRECT" if decision.predicted_label == decision.human_gold_label else "INCORRECT")
    decision.human_reason = reason
    decision.resolved_by = actor_id
    decision.resolved_at = utcnow()
    ex = db.get(EvaluationExample, decision.labelled_example_id) if decision.labelled_example_id else None
    if ex is None:
        case = dict(decision.features or {})
        ex = EvaluationExample(
            org_id=decision.org_id, category=decision.category,
            text=(case.get("status") or "") [:2000], predicted_label=decision.predicted_label,
            gold_label=decision.human_gold_label, features=case,
            score=calibration.score_case(case), score_version=decision.score_version,
            source="HUMAN_RESOLUTION", dataset_version="live", finding_id=decision.finding_id,
            review_id=decision.review_id,
            notes=(f"Gold label from a reviewer resolution ({phrase(decision.outcome)}) of "
                   f"{phrase(decision.category)} on this review"),
            created_by=actor_id)
        db.add(ex)
        db.flush()
        decision.labelled_example_id = ex.id
    else:
        ex.gold_label = decision.human_gold_label
        ex.features = dict(decision.features or {})
        ex.score = calibration.score_case(decision.features or {})
        ex.updated_at = decision.resolved_at
    return decision


def label_on_review_decision(db: Session, review: Review, *, actor_id: uuid.UUID, decision: str,
                             reason: str = "") -> list[PredictionDecision]:
    """Feed the existing approve/reject workflow back into the evaluation dataset and close the
    abstentions that review was waiting on.

    An APPROVE is the human saying nothing in this content is a violation, so every conclusion in
    the review gets that gold label. A REJECT only proves the review-level 'this content is clean'
    claim was wrong - it does not say *which* finding was the offending one - so per-finding
    conclusions are deliberately left unlabelled instead of being guessed at.

    Abstained conclusions the reviewer never resolved individually take the verdict as their gold
    label too, which is what drains the queue; they get no agreement value because there was no
    automated call to agree or disagree with. Like resolve(), this writes only the human columns:
    the automated outcome, score, threshold and calibration version stay exactly as issued.
    """
    rows = (db.query(PredictionDecision)
            .filter(PredictionDecision.review_id == review.id,
                    PredictionDecision.state == "ACTIVE").all())
    gold = "CLEARED" if decision == "APPROVE" else "VIOLATION"
    action = "REVIEW_APPROVED" if decision == "APPROVE" else "REVIEW_REJECTED"
    labelled: list[PredictionDecision] = []
    for p in rows:
        automated = p.outcome in ("ACCEPTED", "REJECTED")
        if automated and p.human_agreement is not None:
            continue
        if not automated and (p.resolved_at or p.human_gold_label):
            continue
        if decision != "APPROVE" and p.finding_id:
            continue
        p.human_action = action
        p.human_gold_label = gold
        p.human_agreement = ("CORRECT" if p.predicted_label == gold else "INCORRECT") if automated else None
        p.human_reason = reason or f"Reviewer decided {phrase(decision)} for the whole review."
        p.resolved_by = actor_id
        p.resolved_at = utcnow()
        case = dict(p.features or {})
        ex = EvaluationExample(
            org_id=p.org_id, category=p.category,
            text=(case.get("status") or "")[:2000], predicted_label=p.predicted_label,
            gold_label=gold, features=case, score=calibration.score_case(case),
            score_version=p.score_version, source="HUMAN_RESOLUTION", dataset_version="live",
            finding_id=p.finding_id, review_id=p.review_id,
            notes=("Gold label from the reviewer's decision on this review "
                   f"({'automated prediction' if automated else 'abstained conclusion'})"),
            created_by=actor_id)
        db.add(ex)
        db.flush()
        p.labelled_example_id = ex.id
        labelled.append(p)
    return labelled


def review_verdict(decisions: list[PredictionDecision]) -> tuple[str, str]:
    """Roll the per-conclusion outcomes up into one review-level verdict.

    Any abstention makes the review an abstention: automating a review requires every single
    conclusion in it to have cleared its own calibrated ceiling."""
    if not decisions:
        return "ABSTAIN", "No conclusion was reached, so a reviewer decides this content."
    if any(d.outcome == "ABSTAINED" for d in decisions):
        n = len([d for d in decisions if d.outcome == "ABSTAINED"])
        return "ABSTAIN", (f"{n} of {len(decisions)} conclusions did not clear their calibrated "
                           f"ceiling, so Argus abstained and asked a reviewer to decide.")
    if any(d.outcome == "REJECTED" for d in decisions):
        return "REJECT", (f"All {len(decisions)} conclusions cleared their calibrated ceiling; "
                          f"every one is an automated violation.")
    return "ACCEPT", (f"All {len(decisions)} conclusions cleared their calibrated ceiling and were "
                      f"automatically approved.")


def set_active_calibration(db: Session, run: CalibrationRun) -> CalibrationRun:
    """Promote one recorded run. Only one run per org+category is live, and activating an
    INSUFFICIENT_DATA run is still meaningful: it records the attempt while every case abstains."""
    others = (db.query(CalibrationRun)
              .filter(CalibrationRun.org_id == run.org_id, CalibrationRun.category == run.category,
                      CalibrationRun.id != run.id, CalibrationRun.active.is_(True)).all())
    for o in others:
        o.active = False
    run.active = True
    db.flush()
    return run


def abstention_queue(db: Session, org_id: uuid.UUID, *, limit: int = 50) -> list[dict]:
    """Conclusions Argus refused to automate, oldest-blocking first inside the newest reviews.

    Everything a reviewer needs before deciding is carried here: what was predicted, the score
    against the calibrated ceiling, why it abstained, the evidence it had and the gaps it saw."""
    rows = (db.query(PredictionDecision)
            .filter(PredictionDecision.org_id == org_id,
                    PredictionDecision.outcome == "ABSTAINED",
                    PredictionDecision.state == "ACTIVE")
            .order_by(PredictionDecision.resolved_at.is_(False),
                      PredictionDecision.created_at.desc())
            .limit(limit).all())
    out: list[dict] = []
    for p in rows:
        review = db.get(Review, p.review_id)
        finding = db.get(ReviewFinding, p.finding_id) if p.finding_id else None
        title = ""
        if review:
            version = db.get(ContentVersion, review.content_version_id)
            item = db.get(ContentItem, version.content_id) if version else None
            title = item.title if item else ""
        ev = p.evidence or {}
        out.append({
            "id": str(p.id), "review_id": str(p.review_id), "finding_id": str(p.finding_id) if p.finding_id else None,
            "title": title, "category": p.category, "predicted_label": p.predicted_label,
            "outcome": p.outcome, "calibrated": p.calibrated, "score": p.score,
            "threshold": p.threshold, "alpha": p.alpha, "gates": p.gates or [],
            "reasons": p.reasons or [], "explanation": p.explanation,
            "calibration_version": p.calibration_version,
            "evidence_available": {"supporting": ev.get("supporting", []),
                                   "conflicting": ev.get("conflicting", []),
                                   "context": ev.get("context", [])},
            "evidence_gaps": ev.get("gaps", []),
            "finding": None if finding is None else {
                "severity": finding.severity, "status": finding.status,
                "original_text": finding.original_text, "explanation": finding.explanation,
                "human_action_required": finding.human_action_required},
            "review_status": review.status if review else None,
            "review_decision": review.decision if review else None,
            "resolved": bool(p.resolved_at), "human_action": p.human_action,
            "created_at": p.created_at.isoformat() if p.created_at else "",
        })
    return out


def abstention_counts(db: Session, org_id: uuid.UUID) -> dict:
    rows = (db.query(PredictionDecision)
            .filter(PredictionDecision.org_id == org_id, PredictionDecision.state == "ACTIVE").all())
    pending = [d for d in rows if d.outcome == "ABSTAINED" and not d.resolved_at]
    return {
        "abstained": len([d for d in rows if d.outcome == "ABSTAINED"]),
        "pending": len(pending),
        "resolved": len([d for d in rows if d.outcome == "ABSTAINED" and d.resolved_at]),
        "by_category": {c: len([d for d in pending if d.category == c])
                        for c in sorted({d.category for d in pending})},
    }


def category_summary(db: Session, org_id: uuid.UUID, *,
                     categories: Sequence[str] | None = None) -> list[dict]:
    """Per-category evaluation view: the dataset that produced the threshold, the threshold
    itself, and the coverage / abstention / risk actually measured from live predictions."""
    from app.schemas.enums import FindingCategory

    cats = list(categories) if categories else [c.value for c in FindingCategory]
    summary: list[dict] = []
    examples = (db.query(EvaluationExample)
                .filter(EvaluationExample.org_id == org_id).all())
    for category in cats:
        cat_examples = [e for e in examples if e.category == category and e.active]
        labelled = [e for e in cat_examples if e.gold_label]
        run = (db.query(CalibrationRun)
               .filter(CalibrationRun.org_id == org_id, CalibrationRun.category == category,
                       CalibrationRun.active.is_(True)).first())
        latest = (db.query(CalibrationRun)
                  .filter(CalibrationRun.org_id == org_id, CalibrationRun.category == category)
                  .order_by(CalibrationRun.created_at.desc(), CalibrationRun.version.desc()).first())
        metrics = live_metrics(db, org_id, category)
        summary.append({
            "category": category,
            "supported": category in settings.selective_categories,
            "calibration": None if run is None else {
                "id": str(run.id), "version": run.version, "status": run.status,
                "method": run.method, "threshold": run.threshold, "alpha": run.alpha,
                "min_samples": run.min_samples, "threshold_margin": run.threshold_margin,
                "score_version": run.score_version, "dataset_version": run.dataset_version,
                "dataset_hash": run.dataset_hash, "coverage": run.coverage,
                "selective_risk": run.selective_risk, "detail": run.detail,
                "calibration_size": run.n_examples, "labelled": run.n_labelled,
                "correct": run.n_correct, "demo_examples": run.n_demo, "real_examples": run.n_real,
                "curve": run.curve or [], "created_at": run.created_at.isoformat() if run.created_at else "",
            },
            "dataset": {
                "examples": len(cat_examples),
                "labelled": len(labelled),
                "demo": len([e for e in cat_examples if e.source == "DEMO"]),
                "human_resolutions": len([e for e in cat_examples if e.source == "HUMAN_RESOLUTION"]),
                "imported": len([e for e in cat_examples if e.source == "IMPORTED"]),
                "score_version_mismatch": len([e for e in cat_examples
                                               if e.score_version != calibration.SCORE_VERSION]),
            },
            "measured": metrics,
            "latest_run_id": str(latest.id) if latest else None,
            "latest_run_status": latest.status if latest else None,
            "latest_run_version": latest.version if latest else None,
            "runs": (db.query(CalibrationRun)
                     .filter(CalibrationRun.org_id == org_id, CalibrationRun.category == category)
                     .count()),
            "last_run_at": (latest.created_at.isoformat() if latest and latest.created_at else None),
        })
    return summary


DEMO_DATASET_VERSION = "demo-1"
DEMO_NOTE = "Synthetic demonstration example - not real user or production data."

# Ten evidence shapes that between them cover every way an automated conclusion can look:
# well-supported in each direction, wrong, ambiguous and evidence-poor. Each is instantiated
# at several agent-confidence levels so the fitted threshold has a real distribution.
_DEMO_ARCHETYPES: tuple[tuple[str, dict, str], ...] = (
    ("cited_violation", {"predicted_label": "VIOLATION", "status": "CONTRADICTED", "severity": "MAJOR",
                         "supporting": 2, "contradicting": 0}, "VIOLATION"),
    ("cited_clearance", {"predicted_label": "CLEARED", "status": "SUPPORTED", "severity": "MINOR",
                         "supporting": 2, "contradicting": 0}, "CLEARED"),
    ("unsupported_claim", {"predicted_label": "VIOLATION", "status": "UNSUPPORTED", "severity": "MAJOR",
                           "supporting": 1, "contradicting": 0}, "VIOLATION"),
    ("out_of_tone", {"predicted_label": "CLEARED", "status": "NOT_APPLICABLE", "severity": "MINOR",
                     "supporting": 1, "contradicting": 0}, "CLEARED"),
    ("false_violation", {"predicted_label": "VIOLATION", "status": "OUTDATED", "severity": "MINOR",
                         "supporting": 1, "contradicting": 0, "unvalidated_citation": 1}, "CLEARED"),
    ("missed_violation", {"predicted_label": "CLEARED", "status": "SUPPORTED", "severity": "MAJOR",
                          "supporting": 1, "contradicting": 1, "scope_matched": False}, "VIOLATION"),
    ("ambiguous_wording", {"predicted_label": "CLEARED", "status": "AMBIGUOUS", "severity": "MINOR",
                           "supporting": 1, "contradicting": 0, "ambiguous": True}, "AMBIGUOUS"),
    ("evidence_poor", {"predicted_label": "VIOLATION", "status": "UNSUPPORTED", "severity": "MAJOR",
                       "supporting": 0, "contradicting": 0, "unvalidated_citation": 2},
     "INSUFFICIENT_EVIDENCE"),
    ("split_sources", {"predicted_label": "VIOLATION", "status": "CONTRADICTED", "severity": "MINOR",
                       "supporting": 2, "contradicting": 2}, "AMBIGUOUS"),
    ("superseded_rule", {"predicted_label": "VIOLATION", "status": "OUTDATED", "severity": "MINOR",
                         "supporting": 1, "contradicting": 0, "stale": True}, "INSUFFICIENT_EVIDENCE"),
)
_DEMO_VARIANTS: tuple[float, ...] = (0.95, 0.90, 0.84, 0.78, 0.72, 0.66)


def demo_cases(categories: Sequence[str]) -> list[dict]:
    """The synthetic evaluation set - every row carries source=DEMO and the demo note."""
    cases: list[dict] = []
    for category in categories:
        for name, base, gold in _DEMO_ARCHETYPES:
            for confidence in _DEMO_VARIANTS:
                features = {"confidence": confidence, "scope_matched": True, "ambiguous": False,
                            "stale": False, "unvalidated_citation": 0, "contradicting": 0,
                            "human_action_required": False, "conflict_unresolved": False,
                            "agent_failed": False, "state": "ACTIVE"}
                features.update(base)
                cases.append({
                    "category": category, "name": name, "features": features,
                    "predicted_label": features["predicted_label"], "gold_label": gold,
                    "text": (f"[synthetic] {category} {name}: agent confidence {confidence}, "
                             f"{features['supporting']} supporting / {features['contradicting']} "
                             f"contradicting approved citation(s), status {features['status']}."),
                })
    return cases


def seed_demo_dataset(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, *,
                      categories: Sequence[str] | None = None,
                      dataset_version: str = DEMO_DATASET_VERSION) -> dict:
    """Insert the synthetic set once per org+category+archetype; existing rows are left alone."""
    cats = list(categories) if categories else list(settings.selective_categories)
    existing = {(e.category, e.notes)
                for e in db.query(EvaluationExample).filter(
                    EvaluationExample.org_id == org_id,
                    EvaluationExample.source == "DEMO").all()}
    created = 0
    for case in demo_cases(cats):
        score = calibration.score_case(case["features"])
        notes = f"{DEMO_NOTE} archetype {case['name']}#{score}"
        if (case["category"], notes) in existing:
            continue
        db.add(EvaluationExample(
            org_id=org_id, category=case["category"], text=case["text"],
            predicted_label=case["predicted_label"], gold_label=case["gold_label"],
            features=case["features"], score=score, score_version=calibration.SCORE_VERSION,
            source="DEMO", dataset_version=dataset_version, notes=notes))
        existing.add((case["category"], notes))
        created += 1
    db.flush()
    return {"created": created, "categories": cats, "dataset_version": dataset_version,
            "archetypes": len(_DEMO_ARCHETYPES), "variants_each": len(_DEMO_VARIANTS),
            "synthetic": True, "note": DEMO_NOTE}


def live_metrics(db: Session, org_id: uuid.UUID, category: str) -> dict:
    """Coverage / abstention / selective risk measured from the predictions actually issued in
    this org, plus the risk-versus-coverage curve over the ones a reviewer has labelled."""
    rows = (db.query(PredictionDecision)
            .filter(PredictionDecision.org_id == org_id, PredictionDecision.category == category,
                    PredictionDecision.state == "ACTIVE").all())
    automated = [d for d in rows if d.outcome in ("ACCEPTED", "REJECTED")]
    abstained = [d for d in rows if d.outcome == "ABSTAINED"]
    labelled = [d for d in automated if d.human_agreement in ("CORRECT", "INCORRECT")]
    errors = [d for d in labelled if d.human_agreement == "INCORRECT"]
    eligible = len(rows)
    curve_rows = [{"score": score,
                   "correct": (d.human_agreement == "CORRECT") if d.human_agreement else None}
                  for d in automated if (score := calibration.score_value(d.score)) is not None]
    return {
        "evaluated": eligible,
        "automated": len(automated),
        "abstained": len(abstained),
        "coverage": round(len(automated) / eligible, 4) if eligible else None,
        "abstention_rate": round(len(abstained) / eligible, 4) if eligible else None,
        "labelled_automated": len(labelled),
        "errors_on_automated": len(errors),
        "selective_risk": round(len(errors) / len(labelled), 4) if labelled else None,
        "unlabelled_automated": len(automated) - len(labelled),
        "pending_abstentions": len([d for d in abstained if not d.resolved_at]),
        "uncalibrated": len([d for d in rows if not d.calibrated]),
        "by_outcome": {o: len([d for d in rows if d.outcome == o])
                       for o in ("ACCEPTED", "REJECTED", "ABSTAINED")},
        "curve": calibration.risk_coverage_curve(curve_rows),
    }
