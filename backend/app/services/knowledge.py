import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.text import distinctive_tokens, numeric_claims
from app.models.graph import ImpactEvent
from app.models.knowledge import KnowledgeItem, KnowledgeSource, KnowledgeVersion
from app.schemas.contracts import RetrievedItem, RetrievedKnowledge
from app.schemas.enums import EntityType, KnowledgeType, Relation
from app.services import audit, graph, reasoning
from app.services.embeddings import EmbeddingService

IMPACT_SEVERITY = {
    "FACT": "HIGH",
    "CLAIM": "HIGH",
    "POLICY": "MEDIUM",
    "GUIDELINE": "MEDIUM",
    "VOICE_RULE": "LOW",
    "TERM": "MEDIUM",
    "PROHIBITED_TERM": "MEDIUM",
    "VISUAL_ASSET": "MEDIUM",
}
DETERMINISTIC_TYPES = {"TERM", "PROHIBITED_TERM", "POLICY", "VOICE_RULE"}
# Types that exist to be *cited* as evidence rather than applied as rules. They reach the agents
# through semantic ranking, which is why they need the lexical pass below.
EVIDENCE_TYPES = {"FACT", "CLAIM", "GUIDELINE", "VISUAL_ASSET"}
MAX_LEXICAL_ITEMS = 6
MIN_SHARED_TOKENS = 2


def create_item(
    db: Session,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    type_: str,
    title: str,
    body: str,
    structured: dict | None = None,
    source_id: uuid.UUID | None = None,
    auto_approve: bool = False,
) -> KnowledgeItem:
    item = KnowledgeItem(
        org_id=org_id,
        source_id=source_id,
        type=type_,
        title=title,
        body=body,
        structured=structured or {},
        status="APPROVED" if auto_approve else "PENDING",
        current_version=1,
        created_by=user_id,
        approved_by=user_id if auto_approve else None,
    )
    db.add(item)
    db.flush()
    version = KnowledgeVersion(
        org_id=org_id, item_id=item.id, version=1, body=body,
        structured=structured or {}, change_note="Initial version", created_by=user_id,
    )
    db.add(version)
    db.flush()
    if auto_approve:
        _activate_item(db, item, version)
    audit.record(db, org_id, user_id, "knowledge.item_created", "knowledge_item", item.id,
                 {"type": type_, "title": title, "status": item.status})
    return item


def _activate_item(db: Session, item: KnowledgeItem, version: KnowledgeVersion) -> None:
    try:
        EmbeddingService().embed_version(db, version)
    except Exception as exc:
        # Approval is the reviewer's decision and must not be lost because indexing failed: the
        # embedding budget ran out or the provider is unreachable. The item stays approved and
        # appears in the knowledge screen's un-indexed count, where re-indexing is one click.
        # No rollback here — that would discard the approval along with the vector.
        audit.record(db, item.org_id, item.created_by, "knowledge.index_deferred", "knowledge_item",
                     item.id, {"version": version.version, "error": str(exc)[:400]})
    node = graph.item_node(db, item.org_id, item)
    if item.source_id:
        source = db.get(KnowledgeSource, item.source_id)
        if source:
            src_node = graph.upsert_node(db, item.org_id, EntityType.SOURCE_DOCUMENT.value, source.id, source.title)
            graph.add_edge(db, item.org_id, node, src_node, Relation.DERIVED_FROM.value,
                           {"why": "extracted from uploaded source", "source_id": str(source.id)})


def approve_item(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, item: KnowledgeItem) -> KnowledgeItem:
    item.status = "APPROVED"
    item.approved_by = user_id
    version = (
        db.query(KnowledgeVersion)
        .filter(KnowledgeVersion.item_id == item.id, KnowledgeVersion.version == item.current_version)
        .first()
    )
    _activate_item(db, item, version)
    audit.record(db, org_id, user_id, "knowledge.item_approved", "knowledge_item", item.id,
                 {"version": item.current_version})
    return item


def reject_item(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, item: KnowledgeItem) -> KnowledgeItem:
    was_approved = item.status == "APPROVED"
    item.status = "REJECTED"
    if was_approved:
        _retract_version(db, org_id, user_id, item.id, item.current_version,
                         f"{item.title} rejected")
    audit.record(db, org_id, user_id, "knowledge.item_rejected", "knowledge_item", item.id)
    return item


def _retract_version(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID,
    item_id: uuid.UUID, version: int, reason: str,
) -> int:
    """Event-sourced invalidation: withdraw assumptions pinned to this version and stale-mark
    dependent findings. Nothing is deleted."""
    if not version:
        return 0
    withdrawn = reasoning.withdraw_assumptions_for_version(db, org_id, item_id, version, user_id, reason)
    staled = reasoning.invalidate_dependents(db, org_id, withdrawn) if withdrawn else []
    if withdrawn:
        audit.record(db, org_id, user_id, "assumption.withdrawn", "knowledge_item", item_id,
                     {"version": version, "reason": reason, "withdrawn_count": len(withdrawn),
                      "withdrawn_ids": withdrawn[:50]})
    if staled:
        audit.record(db, org_id, user_id, "finding.staled", "knowledge_item", item_id,
                     {"count": len(staled), "finding_ids": [str(f.id) for f in staled[:50]]})
    return len(staled)


def create_version(
    db: Session,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    item: KnowledgeItem,
    body: str,
    structured: dict | None,
    change_note: str,
) -> tuple[KnowledgeVersion, ImpactEvent | None]:
    old = (
        db.query(KnowledgeVersion)
        .filter(KnowledgeVersion.item_id == item.id, KnowledgeVersion.version == item.current_version)
        .first()
    )
    if old:
        old.superseded = True
    new_version = KnowledgeVersion(
        org_id=org_id, item_id=item.id, version=item.current_version + 1,
        body=body, structured=structured if structured is not None else item.structured,
        change_note=change_note, created_by=user_id,
    )
    item.body = body
    if structured is not None:
        item.structured = structured
    item.current_version = new_version.version
    db.add(new_version)
    db.flush()

    staled_count = 0
    if old:
        staled_count = _retract_version(
            db, org_id, user_id, item.id, old.version, f"superseded by v{new_version.version}"
        )

    impact = None
    if item.status == "APPROVED":
        _activate_item(db, item, new_version)
        node = graph.item_node(db, org_id, item)
        dependents = graph.traverse_dependents(db, org_id, node.id)
        affected = [
            d for d in dependents
            if d["entity_type"] in ("CONTENT_ITEM", "CONTENT_VERSION", "REVIEW")
        ]
        impact = ImpactEvent(
            org_id=org_id, item_id=item.id, from_version=old.version if old else 0,
            to_version=new_version.version,
            change_summary=change_note or f"{item.title} updated to version {new_version.version}",
            severity=IMPACT_SEVERITY.get(item.type, "MEDIUM"),
            affected_count=len({d["ref_id"] for d in affected}),
        )
        db.add(impact)
        db.flush()
        audit.record(db, org_id, user_id, "knowledge.impact_created", "impact_event", impact.id,
                     {"item_id": str(item.id), "affected": impact.affected_count,
                      "staled_findings": staled_count})
    audit.record(db, org_id, user_id, "knowledge.version_created", "knowledge_item", item.id,
                 {"version": new_version.version, "change_note": change_note})
    return new_version, impact


def _lexical_matches(query: str, items: list[KnowledgeItem]) -> list[tuple[float, KnowledgeItem]]:
    """Approved evidence the content literally speaks to, ranked deterministically.

    A shared numeric phrase is a strong match because it is exactly what Agent 3 cites; shared
    content words alone are weaker, so they score below 1.0 and can be crowded out by the cap.
    """
    query_numbers = numeric_claims(query)
    query_tokens = distinctive_tokens(query)
    scored: list[tuple[float, KnowledgeItem]] = []
    for item in items:
        if numeric_claims(item.body) & query_numbers:
            scored.append((1.0, item))
            continue
        shared = len(distinctive_tokens(item.body) & query_tokens)
        if shared >= MIN_SHARED_TOKENS:
            scored.append((round(min(0.9, shared / 10), 4), item))
    scored.sort(key=lambda pair: (-pair[0], (pair[1].title or "").lower(), str(pair[1].id)))
    return scored[:MAX_LEXICAL_ITEMS]


def retrieve_knowledge(db: Session, org_id: uuid.UUID, query: str, k: int = 8) -> RetrievedKnowledge:
    service = EmbeddingService()
    results: dict[uuid.UUID, RetrievedItem] = {}
    try:
        for version, score in service.search(db, org_id, query[:4000], k=k):
            item = db.get(KnowledgeItem, version.item_id)
            results[item.id] = RetrievedItem(
                item_id=str(item.id), version=version.version, type=item.type,
                title=item.title, body=version.body, structured=version.structured, score=round(score, 4),
            )
    except Exception:
        pass  # semantic retrieval optional; deterministic rules below are mandatory
    rules = (
        db.query(KnowledgeItem)
        .filter(KnowledgeItem.org_id == org_id, KnowledgeItem.status == "APPROVED",
                KnowledgeItem.type.in_(DETERMINISTIC_TYPES))
        .all()
    )
    for item in rules:
        if item.id not in results:
            results[item.id] = RetrievedItem(
                item_id=str(item.id), version=item.current_version, type=item.type,
                title=item.title, body=item.body, structured=item.structured, score=1.0,
            )
    # Ranking cannot be the only road to a citation. The free production embeddings are hash
    # vectors, so an approved fact that matches a claim in the content can score below the top-k
    # and never reach the agents — the review then reports an unverifiable claim while the
    # evidence sat one row outside the context window. This pass is bounded and deterministic, and
    # scans the same approved rows the rule branch above already does.
    if query.strip():
        candidates = (
            db.query(KnowledgeItem)
            .filter(KnowledgeItem.org_id == org_id, KnowledgeItem.status == "APPROVED",
                    KnowledgeItem.type.in_(EVIDENCE_TYPES))
            .all()
        )
        for score, item in _lexical_matches(query[:20000], candidates):
            if item.id not in results:
                results[item.id] = RetrievedItem(
                    item_id=str(item.id), version=item.current_version, type=item.type,
                    title=item.title, body=item.body, structured=item.structured, score=score,
                )
    return RetrievedKnowledge(
        items=list(results.values()),
        knowledge_snapshot={str(iid): r.version for iid, r in results.items()},
    )