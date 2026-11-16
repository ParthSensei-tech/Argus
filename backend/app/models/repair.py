import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.identity import utcnow


class Repair(Base):
    """One run of the constraint-based minimal repair pipeline (stages A-F) for a review.

    Rows are append-only per review: starting a new repair supersedes the previous one
    (mirrors the event-sourced re-run convention used for findings)."""
    __tablename__ = "repairs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviews.id"), index=True)
    content_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("content_versions.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="QUEUED", index=True)
    original_text: Mapped[str] = mapped_column(Text, default="")
    repaired_text: Mapped[str] = mapped_column(Text, default="")
    decomposition: Mapped[dict] = mapped_column(JSON, default=dict)   # stage A: segments + intent/tone/CTA
    constraints: Mapped[list] = mapped_column(JSON, default=list)     # stage B: hard + soft constraint records
    segments: Mapped[list] = mapped_column(JSON, default=list)        # stage C: candidates per affected segment
    solver: Mapped[dict] = mapped_column(JSON, default=dict)          # stage D: CP-SAT status/objective/selections
    verification: Mapped[dict] = mapped_column(JSON, default=dict)    # stage E: deterministic + semantic checks
    explanation: Mapped[list] = mapped_column(JSON, default=list)     # stage F: per-change explanation
    diff: Mapped[list] = mapped_column(JSON, default=list)            # before/after hunks for the UI
    unresolved: Mapped[list] = mapped_column(JSON, default=list)      # issues no repair addressed
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    human_review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repairs.id"), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
