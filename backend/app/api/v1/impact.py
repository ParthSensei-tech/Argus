import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_org, require_roles
from app.models.audit import AuditEvent
from app.models.content import ContentVersion
from app.models.graph import GraphNode, ImpactEvent
from app.models.identity import utcnow
from app.models.review import EvidenceReference, Review, ReviewFinding
from app.schemas.api import ImpactEventOut, ReviewOut
from app.schemas.enums import Role
from app.services import audit, graph
from app.services.jobs import _STALE_REVIEW_STATES, dispatch_review

router = APIRouter(prefix="/impact-events", tags=["impact"])


def settle_reassessing(db: Session, org_id: uuid.UUID | None = None) -> int:
    """Return an event to OPEN once nothing its reassessment started is still running.

    `reassess` puts the event in REASSESSING to stop a second, equally expensive dispatch, but the
    reviews it queues finish on their own schedule, so without this the badge would say
    "re-assessing" forever and the screen would poll forever waiting for a state that never comes.
    The moment it entered REASSESSING is read from the audit trail rather than a timestamp column,
    which keeps this a fact about what actually happened instead of a guess about which reviews
    were the ones dispatched. A reviewer's own "Mark resolved" still wins: RESOLVED is a human
    decision, and this function never touches it.
    """
    q = db.query(ImpactEvent).filter(ImpactEvent.status == "REASSESSING")
    if org_id is not None:
        q = q.filter(ImpactEvent.org_id == org_id)
    settled = 0
    for event in q.all():
        started = (db.query(AuditEvent.created_at)
                     .filter(AuditEvent.org_id == event.org_id,
                             AuditEvent.entity_id == event.id,
                             AuditEvent.action == "impact.reassess_started")
                     .order_by(AuditEvent.created_at.desc()).first())
        if started is None:
            # An event that entered this state before the trail recorded it has no work to wait on.
            running = None
        else:
            running = (db.query(Review.id)
                         .filter(Review.org_id == event.org_id,
                                 Review.status.in_(_STALE_REVIEW_STATES),
                                 Review.created_at >= started[0])
                         .first())
        if running is not None:
            continue
        event.status = "OPEN"
        settled += 1
        audit.record(db, event.org_id, None, "impact.reassess_settled", "impact_event", event.id,
                     {"since": started[0].isoformat() if started else None})
    if settled:
        db.commit()
    return settled


@router.get("", response_model=list[ImpactEventOut])
def list_impact_events(status: str | None = Query(None), ctx=Depends(get_org),
                       db: Session = Depends(get_db)):
    # The screen that shows the badge is the place that learns the work landed; the reaper covers
    # an org nobody is looking at.
    settle_reassessing(db, ctx.org_id)
    q = db.query(ImpactEvent).filter(ImpactEvent.org_id == ctx.org_id)
    if status:
        q = q.filter(ImpactEvent.status == status)
    return q.order_by(ImpactEvent.created_at.desc()).all()


@router.post("/{event_id}/reassess")
def reassess(event_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
             db: Session = Depends(get_db)):
    # Settle first: the guard below is only fair if an event whose work has already landed cannot
    # stay in REASSESSING for ever and refuse a reassessment nobody is actually running.
    settle_reassessing(db, ctx.org_id)
    # Both guards below are only true for the request that holds the row. Without the lock, two
    # clicks read the same OPEN event and each start a reassessment — the expensive leg of this
    # feature — so the second one arrives to find the first already in charge of it.
    event = (db.query(ImpactEvent)
               .filter(ImpactEvent.id == event_id, ImpactEvent.org_id == ctx.org_id)
               .with_for_update()
               .first())
    if not event:
        raise HTTPException(status_code=404, detail="Impact event not found")
    if event.status == "RESOLVED":
        raise HTTPException(status_code=409, detail="Impact event already resolved")
    if event.status == "REASSESSING":
        raise HTTPException(status_code=409,
                            detail="This event is already being re-assessed. Wait for those reviews "
                                   "to finish, or resolve the event to close it.")
    node = (
        db.query(GraphNode)
        .filter(GraphNode.org_id == ctx.org_id, GraphNode.ref_id == event.item_id)
        .first()
    )
    created: list[Review] = []
    stale_findings: list[ReviewFinding] = []
    re_review: list[ContentVersion] = []
    if node:
        deps = graph.traverse_dependents(db, ctx.org_id, node.id)
        version_ids = {
            d["ref_id"] for d in deps if d["entity_type"] == "CONTENT_VERSION" and d["ref_id"]
        }
        # Targeted invalidation: re-evaluate only content versions whose stale findings
        # actually cite the changed rule, instead of blanket-re-reviewing every dependent.
        rows = (
            db.query(ReviewFinding, Review)
            .join(Review, Review.id == ReviewFinding.review_id)
            .join(EvidenceReference, EvidenceReference.finding_id == ReviewFinding.id)
            .filter(ReviewFinding.org_id == ctx.org_id,
                    EvidenceReference.knowledge_item_id == event.item_id,
                    ReviewFinding.state == "STALE",
                    Review.content_version_id.in_(version_ids))
            .distinct()
            .all()
        )
        stale_findings = [f for f, _ in rows]
        for vid in {r.content_version_id for _, r in rows}:
            version = db.get(ContentVersion, vid)
            if not version or version.org_id != ctx.org_id:
                continue
            re_review.append(version)
    event.status = "REASSESSING"
    # This trail row opens the window settle_reassessing() waits on, so it is written before the
    # reviews it dispatched are created: the event is settled once nothing newer than this moment
    # is still running, and that only means something if "newer" includes every review it queued.
    audit.record(db, ctx.org_id, ctx.user.id, "impact.reassess_started", "impact_event", event.id,
                 {"new_reviews": len(re_review), "mode": "targeted",
                  "stale_findings": len(stale_findings)})
    for version in re_review:
        review = Review(org_id=ctx.org_id, content_version_id=version.id, created_by=ctx.user.id)
        db.add(review)
        db.flush()
        created.append(review)
    db.commit()
    for review in created:
        dispatch_review(db, review.id)
    return {"event_id": str(event.id), "new_reviews": [str(r.id) for r in created],
            "targeted_stale_findings": len(stale_findings)}


@router.post("/{event_id}/resolve", response_model=ImpactEventOut)
def resolve(event_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
            db: Session = Depends(get_db)):
    event = db.get(ImpactEvent, event_id)
    if not event or event.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Impact event not found")
    event.status = "RESOLVED"
    event.resolved_at = utcnow()
    audit.record(db, ctx.org_id, ctx.user.id, "impact.resolved", "impact_event", event.id)
    db.commit()
    return event