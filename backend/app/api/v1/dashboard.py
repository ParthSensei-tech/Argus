from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents.base import AGENT_NAMES
from app.core.deps import get_db, get_org
from app.models.content import ContentItem, ContentVersion
from app.models.graph import ImpactEvent
from app.models.knowledge import KnowledgeItem
from app.models.review import AgentRun, Review, ReviewFinding
from app.schemas.enums import ReviewStatus
from app.services import selective_prediction

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _agent_health(db: Session, org, recent: list[Review]) -> list[dict]:
    """Each agent's most recent run in this workspace, read off the reviews actually on record.

    The newest run, not a live probe: an agent is a function, not a process, so there is nothing
    running to ping. A status dot that means "we checked the last time this ran" is honest; one that
    means nothing is worse than none.
    """
    order = {review.id: position for position, review in enumerate(recent)}
    latest: dict[int, tuple[int, AgentRun]] = {}
    if order:
        runs = db.query(AgentRun).filter(AgentRun.org_id == org, AgentRun.review_id.in_(list(order))).all()
        for run in runs:
            position = order[run.review_id]
            if run.agent_id not in latest or position < latest[run.agent_id][0]:
                latest[run.agent_id] = (position, run)
    health = []
    for agent_id, name in AGENT_NAMES.items():
        run = latest.get(agent_id, (None, None))[1]
        health.append({
            "agent_id": agent_id,
            "name": name,
            "status": run.status if run else "NEVER_RAN",
            "provider_outcome": run.provider_outcome if run else "not_asked",
            "model": run.model if run else None,
            "error": (run.error or "")[:200] if run else "",
            "review_id": str(run.review_id) if run else None,
            "ran_at": run.finished_at.isoformat() if run and run.finished_at else None,
        })
    return health


@router.get("/summary")
def summary(ctx=Depends(get_org), db: Session = Depends(get_db)):
    org = ctx.org_id
    review_counts = dict(
        db.query(Review.status, func.count(Review.id)).filter(Review.org_id == org).group_by(Review.status).all()
    )
    risk_counts = dict(
        db.query(Review.risk, func.count(Review.id))
        .filter(Review.org_id == org, Review.risk.isnot(None)).group_by(Review.risk).all()
    )
    knowledge_counts = dict(
        db.query(KnowledgeItem.status, func.count(KnowledgeItem.id))
        .filter(KnowledgeItem.org_id == org).group_by(KnowledgeItem.status).all()
    )
    pending_items = knowledge_counts.get("PENDING", 0)
    awaiting = review_counts.get(ReviewStatus.AWAITING_REVIEW.value, 0)
    open_impacts = (
        db.query(ImpactEvent).filter(ImpactEvent.org_id == org, ImpactEvent.status != "RESOLVED").count()
    )
    recent = (
        db.query(Review).filter(Review.org_id == org).order_by(Review.created_at.desc()).limit(8).all()
    )
    recent_out = []
    for r in recent:
        version = db.get(ContentVersion, r.content_version_id)
        item = db.get(ContentItem, version.content_id) if version else None
        recent_out.append({
            "id": str(r.id), "title": item.title if item else "?", "status": r.status,
            "risk": r.risk, "decision": r.decision, "created_at": r.created_at.isoformat(),
        })
    return {
        "reviews_by_status": review_counts,
        "reviews_by_risk": risk_counts,
        "knowledge_by_status": knowledge_counts,
        "pending_approvals": pending_items + awaiting,
        "pending_knowledge_items": pending_items,
        "awaiting_human_review": awaiting,
        "open_impact_events": open_impacts,
        "total_content_items": db.query(ContentItem).filter(ContentItem.org_id == org).count(),
        "abstentions": selective_prediction.abstention_counts(db, org),
        "recent_reviews": recent_out,
        "agents": _agent_health(db, org, recent),
    }


@router.get("/recurring-issues")
def recurring_issues(ctx=Depends(get_org), db: Session = Depends(get_db)):
    rows = (
        db.query(
            ReviewFinding.category, ReviewFinding.original_text,
            func.count(ReviewFinding.id).label("hits"),
            func.count(func.distinct(ReviewFinding.review_id)).label("reviews"),
        )
        .filter(ReviewFinding.org_id == ctx.org_id, ReviewFinding.dedupe_of.is_(None),
                ReviewFinding.status.notin_(["SUPPORTED", "NOT_APPLICABLE", "INFO"]))
        .group_by(ReviewFinding.category, ReviewFinding.original_text)
        .having(func.count(func.distinct(ReviewFinding.review_id)) >= 2)
        .order_by(func.count(func.distinct(ReviewFinding.review_id)).desc())
        .limit(20)
        .all()
    )
    return [
        {"category": r.category, "text": r.original_text[:300], "occurrences": r.hits, "reviews_affected": r.reviews}
        for r in rows
    ]