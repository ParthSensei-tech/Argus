import hashlib
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.agents.orchestrator import reset_for_rerun
from app.core.deps import get_db, get_org, require_roles
from app.models.content import ContentItem, ContentVersion, UploadedFile
from app.models.identity import utcnow
from app.models.prediction import PredictionDecision
from app.models.repair import Repair
from app.models.review import (
    AgentRun,
    CorrectionSuggestion,
    EvidenceReference,
    Review,
    ReviewDecision,
    ReviewFinding,
)
from app.schemas.api import (
    AgentRunOut,
    CorrectionOut,
    DecisionIn,
    EvidenceOut,
    FindingOut,
    RerunIn,
    ReviewCreate,
    ReviewOut,
)
from app.schemas.enums import Decision, EntityType, Relation, ReviewStatus, Role
from app.schemas.prediction import PredictionOut, ResolutionIn
from app.services import audit, graph, reasoning, selective_prediction
from app.services.prose import counted, phrase
from app.services.jobs import (
    _STALE_REPAIR_STATES,
    dispatch_repair,
    dispatch_review,
)

router = APIRouter(prefix="/reviews", tags=["reviews"])

ACTIVE_STATUSES = {s.value for s in ReviewStatus if s not in (ReviewStatus.COMPLETED, ReviewStatus.FAILED)}


def _get_review(db: Session, org_id: uuid.UUID, review_id: uuid.UUID, *,
                for_update: bool = False) -> Review:
    if for_update:
        # Take the write lock *before* the state is judged, not after. Two reviewers who act on the
        # same screen read the same unlocked row, both pass the guard below it, and the second write
        # silently replaces the first human's decision.
        review = (db.query(Review)
                    .filter(Review.id == review_id, Review.org_id == org_id)
                    .with_for_update()
                    .first())
    else:
        review = db.get(Review, review_id)
    if not review or review.org_id != org_id:
        raise HTTPException(status_code=404, detail="Review not found")
    return review


def _content(db: Session, review: Review, *, required: bool = True):
    """The item and version a review points at.

    A review whose version row is gone is corrupt data, not a server fault: the list keeps showing
    it (one broken row must not blank the whole page), and opening it says what is missing instead
    of raising AttributeError out of a `None.content_id`.
    """
    version = db.get(ContentVersion, review.content_version_id)
    item = db.get(ContentItem, version.content_id) if version else None
    if version is None or item is None:
        if not required:
            return None, None
        raise HTTPException(status_code=404,
                            detail="This review's content version is missing, so it cannot be opened. "
                                   "Submit the content again.")
    return item, version


@router.post("", response_model=ReviewOut)
def create_review(payload: ReviewCreate, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)),
                  db: Session = Depends(get_db)):
    if payload.input_type not in ("TEXT", "IMAGE", "DOCUMENT", "EMAIL", "VIDEO", "AUDIO"):
        raise HTTPException(status_code=400,
                            detail="input_type must be TEXT, IMAGE, DOCUMENT, EMAIL, VIDEO or AUDIO")
    if payload.input_type == "TEXT" and not payload.raw_text.strip():
        raise HTTPException(status_code=400, detail="raw_text is required for TEXT submissions")
    file_record = None
    if payload.file_id:
        file_record = db.get(UploadedFile, payload.file_id)
        if not file_record or file_record.org_id != ctx.org_id:
            raise HTTPException(status_code=404, detail="File not found")
    if payload.input_type != "TEXT" and not file_record:
        raise HTTPException(status_code=400,
                            detail="file_id is required for IMAGE, DOCUMENT, EMAIL, VIDEO and AUDIO submissions")

    item = ContentItem(
        org_id=ctx.org_id, title=payload.title, input_type=payload.input_type,
        channel=payload.channel, content_type=payload.content_type, audience=payload.audience,
        campaign=payload.campaign, context=payload.context, created_by=ctx.user.id,
    )
    db.add(item)
    db.flush()
    digest = hashlib.sha256(
        (payload.raw_text or (file_record.sha256 if file_record else "")).encode()
    ).hexdigest()
    version = ContentVersion(
        org_id=ctx.org_id, content_id=item.id, version=1, raw_text=payload.raw_text,
        canonical={"input_type": payload.input_type}, file_id=payload.file_id, sha256=digest,
    )
    db.add(version)
    db.flush()
    review = Review(org_id=ctx.org_id, content_version_id=version.id, created_by=ctx.user.id)
    db.add(review)
    db.flush()
    ci_node = graph.upsert_node(db, ctx.org_id, EntityType.CONTENT_ITEM.value, item.id, item.title)
    cv_node = graph.upsert_node(db, ctx.org_id, EntityType.CONTENT_VERSION.value, version.id,
                                f"{item.title} v1")
    graph.add_edge(db, ctx.org_id, cv_node, ci_node, Relation.DERIVED_FROM.value,
                   {"why": "submitted for review", "review_id": str(review.id)})
    audit.record(db, ctx.org_id, ctx.user.id, "review.submitted", "review", review.id,
                 {"input_type": payload.input_type, "title": payload.title})
    db.commit()
    dispatch_review(db, review.id)
    return review


@router.get("")
def list_reviews(status: str | None = Query(None), abstained: bool | None = Query(None),
                 limit: int = Query(50, ge=1, le=200), ctx=Depends(get_org), db: Session = Depends(get_db)):
    q = db.query(Review).filter(Review.org_id == ctx.org_id)
    if status:
        q = q.filter(Review.status == status)
    reviews = q.order_by(Review.created_at.desc()).limit(limit).all()
    out = []
    for r in reviews:
        item, version = _content(db, r, required=False)
        pending = (db.query(PredictionDecision)
                   .filter(PredictionDecision.review_id == r.id,
                           PredictionDecision.outcome == "ABSTAINED",
                           PredictionDecision.state == "ACTIVE",
                           PredictionDecision.resolved_at.is_(None)).count())
        if abstained is True and pending == 0:
            continue
        if abstained is False and pending > 0:
            continue
        out.append({
            **ReviewOut.model_validate(r).model_dump(),
            "title": item.title if item else "(content no longer available)",
            "input_type": item.input_type if item else "TEXT",
            "channel": item.channel if item else None,
            "version": version.version if version else 0,
            "pending_abstentions": pending,
        })
    return out


@router.get("/{review_id}")
def get_review(review_id: uuid.UUID, ctx=Depends(get_org), db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id)
    item, version = _content(db, review)
    agents_q = (
        db.query(AgentRun).filter(AgentRun.review_id == review.id)
        .order_by(AgentRun.agent_id, AgentRun.started_at.desc()).all()
    )
    latest_runs: dict[int, AgentRun] = {}
    for a in agents_q:
        latest_runs.setdefault(a.agent_id, a)
    agents = [latest_runs[k] for k in sorted(latest_runs)]
    findings = (
        db.query(ReviewFinding)
        .filter(ReviewFinding.review_id == review.id, ReviewFinding.state != "SUPERSEDED")
        .all()
    )
    finding_ids = [f.id for f in findings]
    evidence = (
        db.query(EvidenceReference).filter(EvidenceReference.finding_id.in_(finding_ids)).all()
        if finding_ids else []
    )
    corrections = (
        db.query(CorrectionSuggestion)
        .filter(CorrectionSuggestion.review_id == review.id,
                CorrectionSuggestion.finding_id.in_(finding_ids)).all()
        if finding_ids else []
    )
    decisions = (
        db.query(ReviewDecision).filter(ReviewDecision.review_id == review.id)
        .order_by(ReviewDecision.created_at.desc()).all()
    )
    ev_by_finding: dict[uuid.UUID, list] = {}
    for e in evidence:
        ev_by_finding.setdefault(e.finding_id, []).append(EvidenceOut.model_validate(e).model_dump())
    # Selective-prediction outcomes for the live findings of this review. Absent rows mean the
    # decision layer did not run for that conclusion, which the UI reports as an abstention.
    predictions = (db.query(PredictionDecision)
                   .filter(PredictionDecision.review_id == review.id,
                           PredictionDecision.state == "ACTIVE").all())
    pred_by_finding: dict[uuid.UUID, dict] = {}
    for p in predictions:
        if p.finding_id:
            pred_by_finding[p.finding_id] = _prediction_out(p)
    review_prediction = next((_prediction_out(p) for p in predictions if not p.finding_id), None)
    return {
        "review": ReviewOut.model_validate(review).model_dump(),
        "prediction": review_prediction,
        "content": {
            "id": str(item.id), "title": item.title, "input_type": item.input_type,
            "channel": item.channel, "content_type": item.content_type, "audience": item.audience,
            "campaign": item.campaign, "context": item.context,
            "version": version.version, "raw_text": version.raw_text,
            "canonical": version.canonical, "file_id": str(version.file_id) if version.file_id else None,
        },
        "agents": [AgentRunOut.model_validate(a).model_dump() for a in agents],
        "findings": [
            {**FindingOut.model_validate(f).model_dump(), "evidence": ev_by_finding.get(f.id, []),
             "prediction": pred_by_finding.get(f.id)}
            for f in findings
        ],
        "corrections": [CorrectionOut.model_validate(c).model_dump() for c in corrections],
        "decisions": [
            {"id": str(d.id), "decision": d.decision, "reason": d.reason,
             "override_critical": d.override_critical, "decided_by": str(d.decided_by),
             "created_at": d.created_at.isoformat()}
            for d in decisions
        ],
    }


@router.get("/{review_id}/findings/{finding_id}/trace")
def finding_trace(review_id: uuid.UUID, finding_id: uuid.UUID,
                  as_of: str | None = Query(None), ctx=Depends(get_org),
                  db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id)
    finding = db.get(ReviewFinding, finding_id)
    if not finding or finding.review_id != review.id or finding.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Finding not found")
    dt = None
    if as_of:
        try:
            dt = datetime.fromisoformat(as_of)
        except ValueError:
            raise HTTPException(status_code=400, detail="as_of must be an ISO-8601 datetime")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return reasoning.build_trace(db, ctx.org_id, finding, review, dt)


@router.post("/{review_id}/rerun", response_model=ReviewOut)
def rerun_review(review_id: uuid.UUID, payload: RerunIn,
                 ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)), db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id, for_update=True)
    # "Still running" means a worker holds it. A QUEUED row is the opposite: the API accepted the
    # review, then the worker died or the host spun down before anything picked it up, so the only
    # way to get the review analysed at all is to run it now.
    if review.status in ACTIVE_STATUSES - {ReviewStatus.AWAITING_REVIEW.value, ReviewStatus.QUEUED.value}:
        raise HTTPException(status_code=409, detail="Review is still running")
    item, version = _content(db, review)
    if payload.raw_text is not None and payload.raw_text.strip():
        item.current_version += 1
        new_version = ContentVersion(
            org_id=ctx.org_id, content_id=item.id, version=item.current_version,
            raw_text=payload.raw_text, canonical={}, file_id=version.file_id,
            sha256=hashlib.sha256(payload.raw_text.encode()).hexdigest(),
        )
        db.add(new_version)
        db.flush()
        review.content_version_id = new_version.id
        cv_node = graph.upsert_node(db, ctx.org_id, EntityType.CONTENT_VERSION.value, new_version.id,
                                    f"{item.title} v{new_version.version}")
        ci_node = graph.upsert_node(db, ctx.org_id, EntityType.CONTENT_ITEM.value, item.id, item.title)
        graph.add_edge(db, ctx.org_id, cv_node, ci_node, Relation.DERIVED_FROM.value,
                       {"why": "revised submission", "review_id": str(review.id)})
    superseded = reset_for_rerun(db, review)
    review.decision = None
    review.decision_reason = None
    review.decided_by = None
    review.decided_at = None
    audit.record(db, ctx.org_id, ctx.user.id, "review.rerun", "review", review.id,
                 {"new_text": payload.raw_text is not None, "superseded_findings": superseded})
    db.commit()
    dispatch_review(db, review.id)
    return review


@router.post("/{review_id}/corrections/{correction_id}", response_model=CorrectionOut)
def decide_correction(review_id: uuid.UUID, correction_id: uuid.UUID, accept: bool = Query(...),
                      ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER, Role.EDITOR)),
                      db: Session = Depends(get_db)):
    _get_review(db, ctx.org_id, review_id)
    correction = db.get(CorrectionSuggestion, correction_id)
    if not correction or correction.review_id != review_id or correction.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Correction not found")
    correction.status = "ACCEPTED" if accept else "REJECTED"
    correction.decided_by = ctx.user.id
    correction.decided_at = utcnow()
    audit.record(db, ctx.org_id, ctx.user.id, "review.correction_decided", "correction_suggestion",
                 correction.id, {"accept": accept})
    db.commit()
    return correction


@router.post("/{review_id}/predictions/{prediction_id}/resolve", response_model=dict)
def resolve_prediction(review_id: uuid.UUID, prediction_id: uuid.UUID, payload: ResolutionIn,
                       ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                       db: Session = Depends(get_db)):
    """Human resolution of one abstained conclusion.

    Only the human columns of the prediction are written, so the automated outcome, its score,
    threshold and calibration version stay traceable. The reviewer's label is captured as a real
    (source=HUMAN_RESOLUTION) evaluation example for later calibrations."""
    review = _get_review(db, ctx.org_id, review_id, for_update=True)
    # Read the row under a write lock, not with a plain get(). Two reviewers who both see one
    # abstention can press Resolve at the same instant, and a check-then-write on an unlocked row
    # lets the second pass the "already resolved" test and overwrite the first human's label.
    pred = (db.query(PredictionDecision)
              .filter(PredictionDecision.id == prediction_id,
                      PredictionDecision.review_id == review.id,
                      PredictionDecision.org_id == ctx.org_id)
              .with_for_update()
              .first())
    if not pred:
        raise HTTPException(status_code=404, detail="Prediction not found")
    if pred.outcome != "ABSTAINED":
        raise HTTPException(status_code=409,
                            detail="Only abstained conclusions are routed for human resolution")
    if pred.resolved_at:
        raise HTTPException(status_code=409, detail=f"Already resolved ({phrase(pred.human_action)})")
    # The lock above is only real on Postgres; SQLite silently drops FOR UPDATE, which is the
    # dialect this repo runs on in dev. Claiming the row with a conditional UPDATE is atomic on
    # every engine, so a reviewer's label cannot be overwritten by a second one that read the
    # "unresolved" state a moment earlier. If the claim matches nothing, somebody else won the row
    # and their label stays the one on record.
    claimed = (db.query(PredictionDecision)
                 .filter(PredictionDecision.id == pred.id,
                         PredictionDecision.resolved_at.is_(None))
                 .update({"resolved_at": utcnow()}, synchronize_session=False))
    if not claimed:
        db.rollback()
        raise HTTPException(status_code=409,
                            detail="Already resolved: the other reviewer's label is the one on record.")
    selective_prediction.resolve(db, pred, actor_id=ctx.user.id, action=payload.action,
                                 reason=payload.reason)
    remaining = (db.query(PredictionDecision)
                 .filter(PredictionDecision.review_id == review.id,
                         PredictionDecision.state == "ACTIVE",
                         PredictionDecision.outcome == "ABSTAINED",
                         PredictionDecision.resolved_at.is_(None)).count())
    review.abstention_count = remaining
    audit.record(db, ctx.org_id, ctx.user.id, "prediction.resolved", "prediction_decision", pred.id,
                 {"action": payload.action, "outcome": pred.outcome,
                  "automated_label": pred.predicted_label, "gold_label": pred.human_gold_label,
                  "agreement": pred.human_agreement, "calibration_version": pred.calibration_version,
                  "pending_abstentions": remaining})
    db.commit()
    return _prediction_out(pred)


def _prediction_out(p: PredictionDecision) -> dict:
    body = PredictionOut.model_validate(p).model_dump()
    body["human_resolved"] = bool(p.resolved_at)
    return body


def _repair_out(r: Repair) -> dict:
    return {
        "id": str(r.id), "review_id": str(r.review_id), "status": r.status,
        "original_text": r.original_text, "repaired_text": r.repaired_text,
        "decomposition": r.decomposition or {}, "constraints": r.constraints or [],
        "segments": r.segments or [], "solver": r.solver or {},
        "verification": r.verification or {}, "explanation": r.explanation or [],
        "diff": r.diff or [], "unresolved": r.unresolved or [],
        "failure_reason": r.failure_reason, "human_review_required": r.human_review_required,
        "model": r.model, "created_at": r.created_at.isoformat() if r.created_at else "",
        "finished_at": r.finished_at.isoformat() if r.finished_at else None, "error": r.error,
    }


@router.post("/{review_id}/repair")
def start_repair(review_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR, Role.REVIEWER)),
                 db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id, for_update=True)
    if review.status not in (ReviewStatus.AWAITING_REVIEW.value, ReviewStatus.COMPLETED.value):
        raise HTTPException(status_code=409,
                            detail="A repair can only be requested once verification has completed")
    item, version = _content(db, review)
    text = (version.canonical or {}).get("full_text") or version.raw_text or ""
    if not text.strip():
        raise HTTPException(status_code=409, detail="No extracted text available to repair")
    # A second request returns the solve already in flight rather than starting another one. Each
    # repair call is the expensive leg of the product, so "click Repair twice" must cost one solve,
    # not two — and the reviewer watching the panel gets the same repair id either way.
    in_flight = (db.query(Repair)
                 .filter(Repair.review_id == review.id,
                         Repair.status.in_(_STALE_REPAIR_STATES))
                 .order_by(Repair.created_at.desc()).first())
    if in_flight:
        return _repair_out(in_flight)
    repair = Repair(org_id=ctx.org_id, review_id=review.id, content_version_id=version.id,
                    original_text=text, created_by=ctx.user.id)
    db.add(repair)
    db.flush()
    # The model's promise is that repairs are append-only and a new one supersedes the previous, and
    # get_repair already reads the newest row. Without writing the pointer back, that history is
    # only implied: a reviewer looking at an older repair cannot tell a replaced one from a stale one.
    replaced = (db.query(Repair)
                .filter(Repair.review_id == review.id, Repair.id != repair.id,
                        Repair.superseded_by.is_(None)).all())
    for previous in replaced:
        previous.superseded_by = repair.id
    audit.record(db, ctx.org_id, ctx.user.id, "review.repair_requested", "repair", repair.id,
                 {"review_id": str(review.id), "supersedes": [str(p.id) for p in replaced]})
    db.commit()
    dispatch_repair(db, repair.id)
    return _repair_out(repair)


@router.get("/{review_id}/repair")
def get_repair(review_id: uuid.UUID, ctx=Depends(get_org), db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id)
    repair = (db.query(Repair)
              .filter(Repair.review_id == review.id, Repair.org_id == ctx.org_id)
              .order_by(Repair.created_at.desc()).first())
    if not repair:
        raise HTTPException(status_code=404, detail="No repair has been run for this review")
    return _repair_out(repair)


@router.post("/{review_id}/decision", response_model=ReviewOut)
def decide_review(review_id: uuid.UUID, payload: DecisionIn,
                  ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)), db: Session = Depends(get_db)):
    review = _get_review(db, ctx.org_id, review_id, for_update=True)
    if review.status != ReviewStatus.AWAITING_REVIEW.value:
        raise HTTPException(status_code=409, detail=f"This review is not awaiting a decision (it is {phrase(review.status)})")
    if payload.decision == Decision.APPROVE:
        critical = (
            db.query(ReviewFinding)
            .filter(ReviewFinding.review_id == review.id, ReviewFinding.severity == "CRITICAL",
                    ReviewFinding.dedupe_of.is_(None),
                    ReviewFinding.status.notin_(["SUPPORTED", "NOT_APPLICABLE", "INFO"]))
            .count()
        )
        if critical and not payload.override_critical:
            raise HTTPException(
                status_code=409,
                detail=(f"{counted(critical, 'unresolved critical finding')} still stands. Add a reason "
                             "and choose approve-anyway to override.")
            )
        if critical and not payload.reason.strip():
            raise HTTPException(status_code=400, detail="A reason is required when overriding critical findings")
    decision = ReviewDecision(
        org_id=ctx.org_id, review_id=review.id, decision=payload.decision.value,
        reason=payload.reason, override_critical=payload.override_critical, decided_by=ctx.user.id,
    )
    db.add(decision)
    db.flush()
    review.decision = payload.decision.value
    review.decision_reason = payload.reason
    review.decided_by = ctx.user.id
    review.decided_at = utcnow()
    review.status = ReviewStatus.COMPLETED.value
    item, version = _content(db, review)
    d_node = graph.upsert_node(db, ctx.org_id, EntityType.APPROVAL_DECISION.value, decision.id,
                               f"{payload.decision.value}: {item.title}")
    r_node = graph.upsert_node(db, ctx.org_id, EntityType.REVIEW.value, review.id,
                               f"Review of {item.title}")
    graph.add_edge(db, ctx.org_id, d_node, r_node, Relation.APPLIES_TO.value,
                   {"why": payload.reason or "human decision", "decided_by": str(ctx.user.id)})
    if payload.decision == Decision.APPROVE:
        cv_node = graph.upsert_node(db, ctx.org_id, EntityType.CONTENT_VERSION.value, version.id,
                                    f"{item.title} v{version.version}")
        graph.add_edge(db, ctx.org_id, cv_node, d_node, Relation.APPROVED_UNDER.value,
                       {"decision_id": str(decision.id), "decided_by": str(ctx.user.id)})
    audit.record(db, ctx.org_id, ctx.user.id, "review.decided", "review", review.id,
                 {"decision": payload.decision.value, "override_critical": payload.override_critical,
                  "reason": payload.reason})
    # The human verdict doubles as the gold label for whatever Argus automated here, which is how
    # the measured error rate on auto-decided cases gets real data without a second review screen.
    labelled = selective_prediction.label_on_review_decision(
        db, review, actor_id=ctx.user.id, decision=payload.decision.value, reason=payload.reason)
    review.abstention_count = (db.query(PredictionDecision)
        .filter(PredictionDecision.review_id == review.id,
                PredictionDecision.state == "ACTIVE",
                PredictionDecision.outcome == "ABSTAINED",
                PredictionDecision.resolved_at.is_(None)).count())
    if labelled:
        audit.record(db, ctx.org_id, ctx.user.id, "prediction.labelled_by_decision", "review",
                     review.id, {"decision": payload.decision.value,
                                 "labelled": len(labelled),
                                 "agreement": [p.human_agreement for p in labelled]})
    db.commit()
    return review