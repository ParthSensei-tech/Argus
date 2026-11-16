import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import get_db, get_org, require_roles
from app.models.content import UploadedFile
from app.models.knowledge import BrandProfile, KnowledgeItem, KnowledgeSource, KnowledgeVersion
from app.schemas.api import (
    BrandProfileIn,
    BrandProfileOut,
    ItemCreate,
    ItemOut,
    SourceCreate,
    SourceOut,
    UrlSourceCreate,
    VersionCreate,
    VersionOut,
)
from app.schemas.enums import EntityType, Role
from app.services import audit, knowledge
from app.services.embeddings import EmbeddingService
from app.services.jobs import dispatch_ingest
from app.services.web_ingest import UrlIngestError, validate_public_url

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _get_item(db: Session, org_id: uuid.UUID, item_id: uuid.UUID, *,
              for_update: bool = False) -> KnowledgeItem:
    if for_update:
        # Approval is judged from the row's status, so the status has to be read under the write
        # lock: two reviewers clicking at the same instant would otherwise both see PENDING and
        # each create the same approved rule, with two audit events claiming one decision.
        item = (db.query(KnowledgeItem)
                  .filter(KnowledgeItem.id == item_id, KnowledgeItem.org_id == org_id)
                  .with_for_update()
                  .first())
    else:
        item = db.get(KnowledgeItem, item_id)
    if not item or item.org_id != org_id:
        raise HTTPException(status_code=404, detail="Knowledge item not found")
    return item


@router.get("/sources", response_model=list[SourceOut])
def list_sources(ctx=Depends(get_org), db: Session = Depends(get_db)):
    return (
        db.query(KnowledgeSource)
        .filter(KnowledgeSource.org_id == ctx.org_id)
        .order_by(KnowledgeSource.created_at.desc())
        .all()
    )


@router.post("/sources", response_model=SourceOut)
def create_source(payload: SourceCreate, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)),
                  db: Session = Depends(get_db)):
    if payload.file_id:
        f = db.get(UploadedFile, payload.file_id)
        if not f or f.org_id != ctx.org_id:
            raise HTTPException(status_code=404, detail="File not found")
    source = KnowledgeSource(
        org_id=ctx.org_id, title=payload.title, kind=payload.kind,
        file_id=payload.file_id, submitted_by=ctx.user.id,
        # A file has to be read before it can be reviewed, and that happens on a job thread, so the
        # row says so from the start instead of looking finished the moment it is posted.
        status="QUEUED" if payload.file_id else "PENDING",
    )
    db.add(source)
    db.commit()
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.source_created", "knowledge_source", source.id,
                 {"title": source.title})
    db.commit()
    if source.file_id:
        dispatch_ingest(db, source.id)
    return source


@router.post("/sources/url", response_model=SourceOut)
def create_url_source(payload: UrlSourceCreate, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)),
                      db: Session = Depends(get_db)):
    """Queue a public web page for knowledge proposal extraction.

    Only the address is checked here — scheme, host, port and every DNS answer, which is the part
    a reviewer can get wrong and can be answered at once. The page itself is fetched by the ingest
    job, because a slow site must not hold the request open: the source comes back QUEUED, and the
    knowledge screen polls it the way it polls a review."""
    try:
        url = validate_public_url(payload.url)
    except UrlIngestError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    source = KnowledgeSource(
        org_id=ctx.org_id, title=(payload.title.strip() or url)[:400], kind="URL", url=url,
        status="QUEUED", submitted_by=ctx.user.id,
    )
    db.add(source)
    db.commit()
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.source_url_queued", "knowledge_source",
                 source.id, {"url": url[:1000]})
    db.commit()
    dispatch_ingest(db, source.id)
    return source


@router.post("/sources/{source_id}/reject", response_model=SourceOut)
def reject_source(source_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                  db: Session = Depends(get_db)):
    source = db.get(KnowledgeSource, source_id)
    if not source or source.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Source not found")
    source.status = "REJECTED"
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.source_rejected", "knowledge_source", source.id)
    for item in db.query(KnowledgeItem).filter(KnowledgeItem.source_id == source.id,
                                               KnowledgeItem.status == "PENDING").all():
        knowledge.reject_item(db, ctx.org_id, ctx.user.id, item)
    db.commit()
    return source


@router.get("/sources/{source_id}")
def get_source(source_id: uuid.UUID, ctx=Depends(get_org), db: Session = Depends(get_db)):
    source = db.get(KnowledgeSource, source_id)
    if not source or source.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Source not found")
    items = db.query(KnowledgeItem).filter(KnowledgeItem.source_id == source.id).all()
    return {"source": SourceOut.model_validate(source), "items": [ItemOut.model_validate(i) for i in items]}


@router.post("/sources/{source_id}/approve", response_model=SourceOut)
def approve_source(source_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                   db: Session = Depends(get_db)):
    source = db.get(KnowledgeSource, source_id)
    if not source or source.org_id != ctx.org_id:
        raise HTTPException(status_code=404, detail="Source not found")
    source.status = "APPROVED"
    source.approved_by = ctx.user.id
    from app.models.identity import utcnow
    source.approved_at = utcnow()
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.source_approved", "knowledge_source", source.id)
    db.commit()
    return source


@router.get("/items", response_model=list[ItemOut])
def list_items(status: str | None = Query(None), type: str | None = Query(None),
               ctx=Depends(get_org), db: Session = Depends(get_db)):
    q = db.query(KnowledgeItem).filter(KnowledgeItem.org_id == ctx.org_id)
    if status:
        q = q.filter(KnowledgeItem.status == status)
    if type:
        q = q.filter(KnowledgeItem.type == type)
    return q.order_by(KnowledgeItem.updated_at.desc()).all()


@router.post("/items", response_model=ItemOut)
def create_item(payload: ItemCreate, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)),
                db: Session = Depends(get_db)):
    item = knowledge.create_item(
        db, ctx.org_id, ctx.user.id, payload.type.value, payload.title,
        payload.body, payload.structured, payload.source_id,
    )
    db.commit()
    return item


@router.get("/items/{item_id}")
def get_item(item_id: uuid.UUID, ctx=Depends(get_org), db: Session = Depends(get_db)):
    item = _get_item(db, ctx.org_id, item_id)
    versions = (
        db.query(KnowledgeVersion)
        .filter(KnowledgeVersion.item_id == item.id)
        .order_by(KnowledgeVersion.version.desc())
        .all()
    )
    return {"item": ItemOut.model_validate(item), "versions": [VersionOut.model_validate(v) for v in versions]}


@router.post("/items/{item_id}/approve", response_model=ItemOut)
def approve_item(item_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                 db: Session = Depends(get_db)):
    item = _get_item(db, ctx.org_id, item_id, for_update=True)
    if item.status == "APPROVED":
        raise HTTPException(status_code=409, detail="Item already approved")
    knowledge.approve_item(db, ctx.org_id, ctx.user.id, item)
    db.commit()
    return item


@router.post("/items/{item_id}/reject", response_model=ItemOut)
def reject_item(item_id: uuid.UUID, ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)),
                db: Session = Depends(get_db)):
    item = _get_item(db, ctx.org_id, item_id)
    knowledge.reject_item(db, ctx.org_id, ctx.user.id, item)
    db.commit()
    return item


@router.post("/items/{item_id}/versions")
def create_version(item_id: uuid.UUID, payload: VersionCreate,
                   ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)), db: Session = Depends(get_db)):
    item = _get_item(db, ctx.org_id, item_id, for_update=True)
    if item.status != "APPROVED":
        raise HTTPException(status_code=409, detail="Only approved items can be versioned; approve or reject first")
    version, impact = knowledge.create_version(
        db, ctx.org_id, ctx.user.id, item, payload.body, payload.structured, payload.change_note,
    )
    db.commit()
    return {
        "version": VersionOut.model_validate(version),
        "impact_event_id": str(impact.id) if impact else None,
        "affected_count": impact.affected_count if impact else 0,
    }


@router.get("/items/{item_id}/versions", response_model=list[VersionOut])
def list_versions(item_id: uuid.UUID, ctx=Depends(get_org), db: Session = Depends(get_db)):
    _get_item(db, ctx.org_id, item_id)
    return (
        db.query(KnowledgeVersion)
        .filter(KnowledgeVersion.item_id == item_id)
        .order_by(KnowledgeVersion.version.desc())
        .all()
    )


@router.get("/brand-profile", response_model=BrandProfileOut | None)
def get_brand_profile(ctx=Depends(get_org), db: Session = Depends(get_db)):
    return db.query(BrandProfile).filter(BrandProfile.org_id == ctx.org_id).first()


@router.put("/brand-profile", response_model=BrandProfileOut)
def put_brand_profile(payload: BrandProfileIn, ctx=Depends(require_roles(Role.ADMIN, Role.EDITOR)),
                      db: Session = Depends(get_db)):
    profile = db.query(BrandProfile).filter(BrandProfile.org_id == ctx.org_id).first()
    if not profile:
        profile = BrandProfile(org_id=ctx.org_id)
        db.add(profile)
    profile.name = payload.name
    profile.description = payload.description
    profile.voice_tone = payload.voice_tone
    profile.colors = payload.colors
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.brand_profile_updated", "brand_profile", profile.id)
    db.commit()
    return profile


@router.get("/index-status")
def index_status(ctx=Depends(get_org), db: Session = Depends(get_db)):
    """How much approved knowledge semantic retrieval can actually see.

    A vector only counts when it was written by the provider now configured, at the width the
    column stores, so switching providers silently shrinks what a review is allowed to cite. The
    number is reported instead of hidden, and re-indexing is one call away."""
    service = EmbeddingService()
    return {"provider": service.provider, "model": service.model_name, "dim": service.dim,
            **service.coverage(db, ctx.org_id)}


@router.post("/reindex")
def reindex(batch: int = Query(50, ge=1, le=200),
             ctx=Depends(require_roles(Role.ADMIN, Role.REVIEWER)), db: Session = Depends(get_db)):
    """Embed approved knowledge the current provider has no vector for. Explicit by design: the
    paid embedding provider must never be called from a page load or a review."""
    result = EmbeddingService().index_approved(db, ctx.org_id, limit=batch)
    audit.record(db, ctx.org_id, ctx.user.id, "knowledge.reindexed",
                 EntityType.ORGANISATION.value, ctx.org_id, result)
    db.commit()
    return result
