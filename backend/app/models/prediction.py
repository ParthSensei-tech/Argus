"""Calibrated selective prediction: labelled evaluation cases, calibration runs, and the
automated outcome recorded for every conclusion Argus reaches (kept separate from the
human decision that may later override it)."""
import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.identity import utcnow


class EvaluationExample(Base):
    """One labelled verification case used to fit and measure a category's decision threshold.

    ``source`` is never defaulted to something that looks real: DEMO rows are synthetic and
    stay labelled as such wherever they are counted."""
    __tablename__ = "evaluation_examples"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    predicted_label: Mapped[str] = mapped_column(String(20), default="VIOLATION")  # VIOLATION | CLEARED
    gold_label: Mapped[str] = mapped_column(String(30), default="VIOLATION")  # + AMBIGUOUS | INSUFFICIENT_EVIDENCE
    features: Mapped[dict] = mapped_column(JSON, default=dict)   # score inputs, see calibration.score_case
    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_version: Mapped[str] = mapped_column(String(40), default="argus-nonconformity-1")
    source: Mapped[str] = mapped_column(String(30), default="DEMO", index=True)  # DEMO | HUMAN_RESOLUTION | IMPORTED
    dataset_version: Mapped[str] = mapped_column(String(40), default="1")
    finding_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("review_findings.id"), nullable=True)
    review_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("reviews.id"), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CalibrationRun(Base):
    """The recorded output of one offline conformal fit for one category, including everything
    needed to reproduce or audit it: dataset hash/version, sample counts, config, curve."""
    __tablename__ = "calibration_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    version: Mapped[str] = mapped_column(String(40), default="")     # human-readable, per org+category
    method: Mapped[str] = mapped_column(String(40), default="split_conformal_quantile")
    status: Mapped[str] = mapped_column(String(30), default="INSUFFICIENT_DATA")  # VALID | INSUFFICIENT_DATA
    alpha: Mapped[float] = mapped_column(Float, default=0.1)
    min_samples: Mapped[int] = mapped_column(Integer, default=20)
    threshold_margin: Mapped[float] = mapped_column(Float, default=0.0)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_version: Mapped[str] = mapped_column(String(40), default="argus-nonconformity-1")
    n_examples: Mapped[int] = mapped_column(Integer, default=0)
    n_labelled: Mapped[int] = mapped_column(Integer, default=0)
    n_correct: Mapped[int] = mapped_column(Integer, default=0)
    n_demo: Mapped[int] = mapped_column(Integer, default=0)
    n_real: Mapped[int] = mapped_column(Integer, default=0)
    dataset_version: Mapped[str] = mapped_column(String(40), default="")
    dataset_hash: Mapped[str] = mapped_column(String(64), default="")
    coverage: Mapped[float | None] = mapped_column(Float, nullable=True)
    selective_risk: Mapped[float | None] = mapped_column(Float, nullable=True)
    curve: Mapped[list] = mapped_column(JSON, default=list)
    weights: Mapped[dict] = mapped_column(JSON, default=dict)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    detail: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PredictionDecision(Base):
    """Selective-prediction outcome for one conclusion, with the human resolution stored in
    separate columns so the automated result and its calibration history are never rewritten."""
    __tablename__ = "prediction_decisions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviews.id"), index=True)
    finding_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("review_findings.id"),
                                                         nullable=True, index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    predicted_label: Mapped[str] = mapped_column(String(20), default="VIOLATION")
    outcome: Mapped[str] = mapped_column(String(20), default="ABSTAINED", index=True)  # ACCEPTED|REJECTED|ABSTAINED
    calibrated: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    alpha: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_version: Mapped[str] = mapped_column(String(40), default="argus-nonconformity-1")
    gates: Mapped[list] = mapped_column(JSON, default=list)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)  # supporting / conflicting / gaps
    features: Mapped[dict] = mapped_column(JSON, default=dict)  # exact score inputs, for reproduction
    explanation: Mapped[str] = mapped_column(Text, default="")
    calibration_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calibration_runs.id"),
                                                                nullable=True, index=True)
    calibration_version: Mapped[str] = mapped_column(String(40), default="")
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")  # ACTIVE | SUPERSEDED
    # --- human columns: the only fields a reviewer resolution may write ---
    human_action: Mapped[str | None] = mapped_column(String(30), nullable=True)  # APPROVE|REJECT|REQUEST_EVIDENCE
    human_gold_label: Mapped[str | None] = mapped_column(String(30), nullable=True)
    human_agreement: Mapped[str | None] = mapped_column(String(20), nullable=True)  # CORRECT | INCORRECT
    human_reason: Mapped[str] = mapped_column(Text, default="")
    labelled_example_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("evaluation_examples.id"),
                                                                 nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
