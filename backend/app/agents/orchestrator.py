import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy.orm import Session

from app.agents import a1_intake, a2_knowledge, a3_claims, a4_policy, a5_visual, a6_adjudication, a7_correction
from app.agents.base import AGENT_NAMES, run_agent
from app.ai.adapter import bind_budget, new_review_budget, reset_budget, use_budget
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.content import ContentItem, ContentVersion, UploadedFile
from app.models.identity import utcnow
from app.models.knowledge import KnowledgeItem
from app.models.prediction import PredictionDecision
from app.models.review import (
    AgentOutput,
    AgentRun,
    CorrectionSuggestion,
    EvidenceReference,
    Review,
    ReviewFinding,
)
from app.schemas.contracts import (
    AdjudicationOutput,
    CanonicalContent,
    CorrectionOutput,
    RetrievedKnowledge,
)
from app.schemas.enums import EntityType, FindingState, Relation, ReviewStatus
from app.services import audit, graph, reasoning, selective_prediction
from app.services.prose import counted
from app.services.extraction import block_location_at
from app.services.storage import get_storage

settings = get_settings()


def _payload(db: Session, run: AgentRun) -> dict:
    out = db.query(AgentOutput).filter(AgentOutput.agent_run_id == run.id).first()
    return out.payload if out else {}


def _set_status(db: Session, review: Review, status: ReviewStatus) -> None:
    review.status = status.value
    db.commit()


def _attach_block_location(f, canonical: dict) -> None:
    """Map a finding's quoted text back to its source block (sheet!cell, page, paragraph...)."""
    loc = f.source_location
    if loc.sheet or loc.cell or loc.page or loc.slide or loc.region:
        return
    idx = loc.char_start
    if idx is None and f.original_text:
        idx = (canonical.get("full_text") or "").find(f.original_text)
        if idx >= 0:
            loc.char_start, loc.char_end = idx, len(f.original_text) + idx
    block_loc = block_location_at(canonical.get("blocks") or [], idx)
    if block_loc:
        current = loc.model_dump()
        for field in ("sheet", "cell", "section", "paragraph", "page", "slide", "region"):
            if current[field] is None and block_loc.get(field) is not None:
                setattr(loc, field, block_loc[field])


def _retired_findings(db: Session, review: Review) -> dict[tuple[str, str], ReviewFinding]:
    """The conclusions a re-run retired, keyed the only way the new run can recognise them.

    reset_for_rerun cannot name a replacement while it marks a row SUPERSEDED — the replacement does
    not exist yet — so the pointer is written here, against the row that answers it. A proof tree
    without it says "this was withdrawn" and gives the reviewer nowhere to follow. Two retired rows
    for the same text and category is a history Argus cannot read, so that key is left unlinked
    rather than guessed at.
    """
    rows = (db.query(ReviewFinding)
            .filter(ReviewFinding.review_id == review.id,
                    ReviewFinding.state == FindingState.SUPERSEDED.value,
                    ReviewFinding.superseded_by.is_(None))
            .order_by(ReviewFinding.created_at.desc())
            .all())
    newest: dict[tuple[str, str], ReviewFinding] = {}
    ambiguous: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.category, row.original_text)
        if key in newest:
            ambiguous.add(key)
            del newest[key]
        elif key not in ambiguous:
            newest[key] = row
    return newest


def _persist_results(
    db: Session,
    review: Review,
    item: ContentItem,
    version: ContentVersion,
    adjudication: AdjudicationOutput,
    corrections: CorrectionOutput,
) -> None:
    key_to_id: dict[str, uuid.UUID] = {}
    cited_items: set[str] = set()
    retired = _retired_findings(db, review)
    canonical = version.canonical or {}
    extraction_a = reasoning.record_extraction_assumption(
        db, review.org_id, review.id, version.id
    )
    for f in adjudication.consolidated:
        if not f.kept:
            continue
        _attach_block_location(f, canonical)
        finding = ReviewFinding(
            org_id=review.org_id, review_id=review.id, agent_id=int(f.finding_key[1]) if f.finding_key else 0,
            category=f.category.value, severity=f.severity.value, status=f.status.value,
            confidence=f.confidence, original_text=f.original_text,
            source_location=f.source_location.model_dump(), explanation=f.explanation,
            policy_reference=f.policy_reference, suggested_correction=f.suggested_correction,
            human_action_required=f.human_action_required, resolution_note=f.resolution_note,
        )
        db.add(finding)
        db.flush()
        previous = retired.pop((finding.category, finding.original_text), None)
        if previous is not None:
            previous.superseded_by = finding.id
        key_to_id[f.finding_key] = finding.id
        cited: list[tuple[KnowledgeItem, int | None]] = []
        for e in f.evidence:
            if not e.knowledge_item_id:
                continue
            try:
                ki = db.get(KnowledgeItem, uuid.UUID(e.knowledge_item_id))
            except (ValueError, TypeError):
                continue
            if not ki or ki.org_id != review.org_id:
                continue
            db.add(EvidenceReference(
                org_id=review.org_id, finding_id=finding.id, knowledge_item_id=ki.id,
                knowledge_version=e.knowledge_version, source_document_id=ki.source_id,
                source_location=e.source_location, excerpt=e.excerpt, relation=e.relation,
            ))
            cited_items.add(str(ki.id))
            cited.append((ki, e.knowledge_version))
        reasoning.record_finding_justification(
            db, review.org_id, review.id, finding.id, cited, extraction_a
        )
    for c in corrections.corrections:
        finding_id = key_to_id.get(c.finding_key) or next(iter(key_to_id.values()), None)
        if not finding_id:
            continue
        db.add(CorrectionSuggestion(
            org_id=review.org_id, review_id=review.id, finding_id=finding_id,
            original_text=c.original_text,
            suggested_text="" if c.no_safe_correction else c.suggested_text,
            explanation=("[No safe automatic correction] " if c.no_safe_correction else "") + c.explanation,
        ))

    ci_node = graph.upsert_node(db, review.org_id, EntityType.CONTENT_ITEM.value, item.id, item.title)
    cv_node = graph.upsert_node(db, review.org_id, EntityType.CONTENT_VERSION.value, version.id,
                                f"{item.title} v{version.version}")
    review_node = graph.upsert_node(db, review.org_id, EntityType.REVIEW.value, review.id,
                                    f"Review of {item.title}")
    prov = {"review_id": str(review.id), "established_by": "orchestrator"}
    graph.add_edge(db, review.org_id, cv_node, ci_node, Relation.DERIVED_FROM.value, prov)
    graph.add_edge(db, review.org_id, cv_node, review_node, Relation.REVIEWED_UNDER.value, prov)
    for finding in (
        db.query(ReviewFinding)
        .filter(ReviewFinding.review_id == review.id, ReviewFinding.state == "ACTIVE")
        .all()
    ):
        f_node = graph.upsert_node(db, review.org_id, EntityType.FINDING.value, finding.id,
                                   finding.explanation[:120] or finding.category)
        graph.add_edge(db, review.org_id, f_node, cv_node, Relation.APPLIES_TO.value, prov)
        for e in db.query(EvidenceReference).filter(EvidenceReference.finding_id == finding.id).all():
            if not e.knowledge_item_id:
                continue
            ki = db.get(KnowledgeItem, e.knowledge_item_id)
            if not ki:
                continue
            k_node = graph.item_node(db, review.org_id, ki)
            rel = Relation.CONTRADICTS.value if e.relation == "CONTRADICTS" else Relation.SUPPORTED_BY.value
            graph.add_edge(db, review.org_id, f_node, k_node, rel,
                           {**prov, "why": e.excerpt[:300], "knowledge_version": e.knowledge_version})
            graph.add_edge(db, review.org_id, review_node, k_node, Relation.REVIEWED_UNDER.value,
                           {**prov, "knowledge_version": e.knowledge_version})
    db.commit()


def _selective_pass(db: Session, review: Review, coverage_gap: str = "") -> dict:
    """Run the calibrated selective-prediction layer and record the review-level verdict.

    coverage_gap names a reason the automated decision must not be made at all — a checking stage
    did not run, so "nothing was flagged" no longer means "nothing is wrong". A crash here degrades
    to a full abstention rather than failing the review: the verification results are already
    committed, and the honest fallback for an unavailable decision layer is human review, not an
    invented outcome."""
    if coverage_gap:
        review.automated_decision = "ABSTAIN"
        review.selective_explanation = coverage_gap
        review.abstention_count = 0
        audit.record(db, review.org_id, review.created_by, "prediction.coverage_blocked", "review",
                     review.id, {"reason": coverage_gap[:500]})
        return {"ACCEPTED": 0, "REJECTED": 0, "ABSTAINED": 0}
    try:
        decisions = selective_prediction.evaluate_review(db, review)
        counts = {o: len([d for d in decisions if d.outcome == o])
                  for o in ("ACCEPTED", "REJECTED", "ABSTAINED")}
        review.automated_decision, review.selective_explanation = \
            selective_prediction.review_verdict(decisions)
        review.abstention_count = counts["ABSTAINED"]
    except Exception as exc:
        db.rollback()
        review = db.get(Review, review.id)
        counts = {"ACCEPTED": 0, "REJECTED": 0, "ABSTAINED": 0}
        review.automated_decision = "ABSTAIN"
        review.selective_explanation = (
            f"The selective prediction stage did not complete ({str(exc)[:200]}), so no automated "
            "decision was made and this review needs a human.")
        review.abstention_count = 0
        audit.record(db, review.org_id, review.created_by, "prediction.failed", "review", review.id,
                     {"error": str(exc)[:500]})
    return counts


def _coverage_note(crashed: list[str], rule_only: list[str]) -> str:
    """A plain-language statement of what this review did not get to check.

    Without it, "no findings" and "nobody looked" are indistinguishable on the review page — which
    is exactly the difference a reviewer is being asked to act on."""
    parts = []
    if crashed:
        parts.append(f"{counted(len(crashed), 'checking stage')} did not complete "
                     f"({'; '.join(crashed)}), so the findings below cover only the stages that ran. "
                     "A human must review the rest.")
    if rule_only:
        parts.append(f"The AI provider did not answer for: {'; '.join(rule_only)}. Those stages ran on "
                     "deterministic brand-rule checks, so semantic issues may be missed.")
    return " ".join(parts)[:1200]


def execute_review(db: Session, review_id: uuid.UUID) -> None:
    review = db.get(Review, review_id)
    if not review:
        return
    # One wall-clock deadline and one request ceiling for the whole review, shared with the
    # specialist threads. A slow or rate-limited provider must degrade stages, never hang the job:
    # the hosted backend dies at its own request timeout long before an unbounded ladder would.
    budget = new_review_budget()
    budget_token = bind_budget(budget)
    started = time.monotonic()
    degraded_stages: list[str] = []
    try:
        version = db.get(ContentVersion, review.content_version_id)
        item = db.get(ContentItem, version.content_id)
        file = db.get(UploadedFile, version.file_id) if version.file_id else None
        storage = get_storage()

        _set_status(db, review, ReviewStatus.EXTRACTING)
        run1 = run_agent(db, review, 1, lambda: a1_intake.run(db, review, version, file, storage))
        canonical = CanonicalContent.model_validate(_payload(db, run1))
        if canonical.extraction_status == "FAILED":
            raise RuntimeError(f"Content extraction failed: {'; '.join(canonical.warnings)}")

        _set_status(db, review, ReviewStatus.LOADING_KNOWLEDGE)
        run2 = run_agent(db, review, 2, lambda: a2_knowledge.run(db, review, canonical))
        knowledge = RetrievedKnowledge.model_validate(_payload(db, run2))

        _set_status(db, review, ReviewStatus.ANALYZING)

        def specialist(agent_id: int):
            session = SessionLocal()
            try:
                with use_budget(budget):  # contextvars do not cross threads; bind it here
                    r = session.get(Review, review_id)
                    if agent_id == 3:
                        fn = lambda: a3_claims.run(session, r, canonical, knowledge)
                    elif agent_id == 4:
                        fn = lambda: a4_policy.run(session, r, canonical, knowledge, item.channel)
                    else:
                        fn = lambda: a5_visual.run(session, r, canonical, knowledge, storage)
                    run = run_agent(session, r, agent_id, fn, applicable=(agent_id != 5 or bool(canonical.images)))
                    return agent_id, run.status, _payload(session, run)
            except Exception as exc:
                return agent_id, "FAILED", {"error": str(exc)}
            finally:
                session.close()

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(specialist, [3, 4, 5]))
        failed_ids = [aid for aid, status, _ in results if status == "FAILED"]
        failed = [f"Agent {aid}: {payload.get('error', 'failed')}" for aid, status, payload in results if status == "FAILED"]
        # A specialist that could not run is disclosed, not fatal. The other specialists keep their
        # findings, adjudication still runs on what exists, and the review is forced to a human:
        # silently failing the whole review used to throw away evidence that had already been
        # produced, and silently continuing would have implied coverage that did not happen.
        payloads = [payload for _, status, payload in results if status == "SUCCESS"]
        if failed:
            degraded_stages.extend(failed)

        _set_status(db, review, ReviewStatus.RESOLVING)
        run6 = run_agent(db, review, 6, lambda: a6_adjudication.run(db, review, payloads))
        adjudication = AdjudicationOutput.model_validate(_payload(db, run6))

        _set_status(db, review, ReviewStatus.CORRECTING)
        intent = {"channel": item.channel, "audience": item.audience, "campaign": item.campaign,
                  "content_type": item.content_type, "context": item.context}
        run7 = run_agent(db, review, 7, lambda: a7_correction.run(db, review, canonical, adjudication, knowledge, intent))
        corrections = CorrectionOutput.model_validate(_payload(db, run7))

        _persist_results(db, review, item, version, adjudication, corrections)
        runs = db.query(AgentRun).filter(AgentRun.review_id == review.id).all()
        judged = [r for r in runs if r.agent_id in (3, 4, 5, 6, 7) and r.status != "NOT_APPLICABLE"]
        # Read from the per-run `degraded` flag, not from run.model: a stage can hold deterministic
        # findings and a model answer at the same time, so the model id cannot say whether the AI
        # contributed. `degraded` says it directly, and nothing has to be excluded by name.
        answered = [r for r in judged if r.provider_outcome == "answered"]
        failed_calls = [r for r in judged if r.provider_outcome == "failed"]
        provider_failures = len(failed_calls) + len(failed_ids)
        # Which engine produced this review, stated in the record itself: "live" when the provider
        # answered every stage that asked it, "hybrid" when some did and some did not,
        # "degraded" when it answered none of them, "rules-only" when no stage needed it at all,
        # and "dev" when no provider is configured. Read from provider_outcome rather than from
        # run.model: a stage can hold rule findings and a model answer at the same time.
        if not settings.ai_available:
            review.ai_mode = "dev"
        elif answered and not failed_calls:
            review.ai_mode = "live"
        elif answered:
            review.ai_mode = "hybrid"
        elif failed_calls:
            review.ai_mode = "degraded"
        else:
            review.ai_mode = "rules-only"
        crashed = [AGENT_NAMES.get(i, f"Agent {i}") for i in failed_ids]
        rule_only = [AGENT_NAMES.get(r.agent_id, f"Agent {r.agent_id}") for r in failed_calls]
        review.coverage_note = _coverage_note(crashed, rule_only)
        review.risk = adjudication.risk.value
        review.status = ReviewStatus.AWAITING_REVIEW.value
        db.commit()
        # Selective prediction reads the persisted findings; it never re-judges content. It is
        # recorded separately because a crash here must degrade to human review, not lose the
        # verification results that were already committed above. A stage that never ran blocks the
        # automated verdict outright: with a hole in coverage, "nothing was flagged" proves nothing.
        blocked = "" if not crashed else (
            f"No automated decision: {counted(len(crashed), 'checking stage')} did not complete "
            f"({'; '.join(crashed)}), so this submission is not fully verified. "
            "A reviewer decides.")
        outcomes = _selective_pass(db, review, blocked)
        db.commit()
        audit.record(db, review.org_id, review.created_by, "review.completed", "review", review.id,
                     {"risk": review.risk, "ai_mode": review.ai_mode, "correlation_id": review.correlation_id,
                      "automated_decision": review.automated_decision,
                      "abstentions": review.abstention_count, "outcomes": outcomes,
                      "degraded_stages": degraded_stages,
                      "crashed_stages": crashed,
                      "provider_failure_count": provider_failures,
                      "ai_stages_answered": len(answered), "ai_stages_judged": len(judged),
                      "provider_seconds_used": round(time.monotonic() - started, 1)})
        db.commit()
    except Exception as exc:
        db.rollback()
        review = db.get(Review, review_id)
        review.status = ReviewStatus.FAILED.value
        review.error = str(exc)[:2000]
        db.commit()
        audit.record(db, review.org_id, review.created_by, "review.failed", "review", review.id, {"error": review.error})
        db.commit()
    finally:
        reset_budget(budget_token)


def reset_for_rerun(db: Session, review: Review) -> int:
    """Event-sourced re-run: prior conclusions stay in the database and are marked SUPERSEDED
    instead of being deleted, so decision history remains queryable. Returns the count."""
    superseded = (
        db.query(ReviewFinding)
        .filter(ReviewFinding.review_id == review.id,
                ReviewFinding.state.in_(["ACTIVE", "STALE"]))
        .update(
            {
                ReviewFinding.state: "SUPERSEDED",
                ReviewFinding.retraction_reason:
                    f"Superseded by re-run at {utcnow().isoformat()}",
            },
            synchronize_session=False,
        )
    )
    review.status = ReviewStatus.QUEUED.value
    review.risk = None
    review.error = None
    review.coverage_note = ""  # describes the run being replaced, not the one about to happen
    db.query(PredictionDecision).filter(PredictionDecision.review_id == review.id,
                                        PredictionDecision.state == "ACTIVE").update(
        {PredictionDecision.state: "SUPERSEDED"}, synchronize_session=False)
    review.automated_decision = None
    review.selective_explanation = ""
    review.abstention_count = 0
    db.commit()
    return superseded