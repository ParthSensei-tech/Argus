"""Shared builders for reasoning-engine tests."""
import uuid

from app.models.content import ContentItem, ContentVersion
from app.models.knowledge import KnowledgeItem, KnowledgeVersion
from app.models.review import Review, ReviewFinding
from app.schemas.enums import ReviewStatus


def make_rule(db, org_id, user_id, *, type_="POLICY", title="Rule", body="B", priority=0,
              scope=None, exceptions=None, versions=1, structured=None):
    item = KnowledgeItem(
        org_id=org_id, type=type_, title=title, body=body, status="APPROVED",
        current_version=versions, created_by=user_id, approved_by=user_id,
        priority=priority, scope=scope or {}, exceptions=exceptions or [],
        structured=structured or {},
    )
    db.add(item)
    db.flush()
    for v in range(1, versions + 1):
        db.add(KnowledgeVersion(
            org_id=org_id, item_id=item.id, version=v, body=body, priority=priority,
            scope=scope or {}, exceptions=exceptions or [], structured=structured or {},
            change_note=f"v{v}", created_by=user_id, superseded=v < versions,
        ))
    db.flush()
    return item


def make_review_with_finding(db, org_id, user_id, *, finding_kwargs=None):
    item = ContentItem(org_id=org_id, title="Post", input_type="TEXT", created_by=user_id)
    db.add(item)
    db.flush()
    version = ContentVersion(org_id=org_id, content_id=item.id, version=1, raw_text="we lead with 40%",
                             canonical={}, sha256="f" * 64)
    db.add(version)
    db.flush()
    review = Review(org_id=org_id, content_version_id=version.id, created_by=user_id,
                    status=ReviewStatus.AWAITING_REVIEW.value)
    db.add(review)
    db.flush()
    defaults = dict(org_id=org_id, review_id=review.id, agent_id=3, category="FACTUAL_CLAIM",
                    severity="MAJOR", status="UNSUPPORTED", explanation="claim needs evidence",
                    original_text="we lead with 40%")
    defaults.update(finding_kwargs or {})
    finding = ReviewFinding(**defaults)
    db.add(finding)
    db.commit()
    return item, version, review, finding


def agent_finding(text, status, item, severity="MAJOR", version=None, category="FACTUAL_CLAIM"):
    return {
        "category": category, "severity": severity, "status": status,
        "confidence": 0.9, "original_text": text, "source_location": {"page": 1},
        "explanation": f"agent says {status.lower()}",
        "evidence": [{
            "knowledge_item_id": str(item.id),
            "knowledge_version": version or item.current_version,
            "excerpt": item.body, "relation": "SUPPORTS" if status == "SUPPORTED" else "CONTRADICTS",
            "source_location": {"page": 2},
        }],
        "policy_reference": None, "suggested_correction": None, "human_action_required": False,
    }


def specialist_payload(agent_id, findings):
    return {"agent_id": agent_id, "findings": findings, "summary": ""}
