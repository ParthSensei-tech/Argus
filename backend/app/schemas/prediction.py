"""API contracts for the calibrated selective-prediction layer."""
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ORM = ConfigDict(from_attributes=True)

GOLD_LABELS = ("VIOLATION", "CLEARED", "AMBIGUOUS", "INSUFFICIENT_EVIDENCE")
PREDICTED_LABELS = ("VIOLATION", "CLEARED")
RESOLUTION_ACTIONS = ("FINDING_UPHELD", "FINDING_OVERTURNED", "EVIDENCE_REQUESTED")


class _ORM(BaseModel):
    model_config = ORM


class ClaimFeatures(BaseModel):
    """The complete, typed set of inputs the nonconformity score is a function of.

    One definition serves both ends of the pipeline. It is the request-body type for evaluation
    examples, so a hand-POSTed ``{"confidence": "abc"}`` is a 422 instead of a 500, and
    ``services/calibration.score_case`` reads exactly these fields, so a value that could crash
    the scorer can never be persisted through the same API that feeds it. Unknown keys are ignored
    rather than rejected: this is the score's input set, and anything else belongs on the finding.

    Every default is the conservative one. An unreported confidence scores as zero confidence,
    which raises nonconformity and pushes the case toward abstention instead of automation.
    """
    model_config = ConfigDict(extra="ignore")

    predicted_label: str = Field(default="", max_length=20)
    status: str = Field(default="", max_length=40)
    severity: str = Field(default="", max_length=20)
    state: str = Field(default="ACTIVE", max_length=20)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    supporting: int = Field(default=0, ge=0, le=10000)
    contradicting: int = Field(default=0, ge=0, le=10000)
    unvalidated_citation: int = Field(default=0, ge=0, le=10000)
    scope_matched: bool | None = None
    ambiguous: bool = False
    stale: bool = False
    human_action_required: bool = False
    conflict: bool = False
    conflict_unresolved: bool = False
    agent_failed: bool = False

    @model_validator(mode="before")
    @classmethod
    def _null_is_absent(cls, value: Any) -> Any:
        """``{"confidence": null}`` means "not reported", which is the field default, not an error."""
        if isinstance(value, Mapping):
            return {k: v for k, v in value.items() if v is not None}
        return value


class EvaluationExampleIn(BaseModel):
    """A labelled verification case. ``source`` is required: demonstration data must never be
    entered in a way that could later be read as real reviewer feedback."""
    category: str = Field(min_length=3, max_length=40)
    text: str = Field(default="", max_length=4000)
    predicted_label: str = Field(default="VIOLATION", max_length=20)
    gold_label: str = Field(min_length=3, max_length=30)
    features: ClaimFeatures = Field(default_factory=ClaimFeatures)
    source: str = Field(default="IMPORTED", max_length=30)
    dataset_version: str = Field(default="1", max_length=40)
    notes: str = Field(default="", max_length=2000)

    @field_validator("predicted_label")
    @classmethod
    def _predicted(cls, v: str) -> str:
        v = v.upper()
        if v not in PREDICTED_LABELS:
            raise ValueError(f"predicted_label must be one of {', '.join(PREDICTED_LABELS)}")
        return v

    @field_validator("gold_label")
    @classmethod
    def _gold(cls, v: str) -> str:
        v = v.upper()
        if v not in GOLD_LABELS:
            raise ValueError(f"gold_label must be one of {', '.join(GOLD_LABELS)}")
        return v

    @field_validator("source")
    @classmethod
    def _source(cls, v: str) -> str:
        v = v.upper()
        if v not in ("DEMO", "IMPORTED", "HUMAN_RESOLUTION"):
            raise ValueError("source must be DEMO, IMPORTED or HUMAN_RESOLUTION")
        return v


class EvaluationExamplePatch(BaseModel):
    gold_label: str | None = Field(default=None, max_length=30)
    features: ClaimFeatures | None = None
    notes: str | None = Field(default=None, max_length=2000)
    active: bool | None = None

    @field_validator("gold_label")
    @classmethod
    def _known(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.upper()
        if v not in GOLD_LABELS:
            raise ValueError(f"unknown gold label '{v}'")
        return v


class EvaluationExampleOut(_ORM):
    id: uuid.UUID
    category: str
    text: str
    predicted_label: str
    gold_label: str
    features: dict
    score: float
    score_version: str
    source: str
    dataset_version: str
    finding_id: uuid.UUID | None
    review_id: uuid.UUID | None
    notes: str
    active: bool
    created_at: datetime


class CalibrationRunIn(BaseModel):
    category: str = Field(min_length=3, max_length=40)
    alpha: float | None = Field(default=None, gt=0, lt=1)
    min_samples: int | None = Field(default=None, ge=1, le=10000)
    threshold_margin: float | None = Field(default=None, ge=0, le=0.5)
    dataset_version: str | None = Field(default=None, max_length=40)
    include_demo: bool | None = None


class CalibrationRunOut(_ORM):
    id: uuid.UUID
    category: str
    version: str
    method: str
    status: str
    alpha: float
    min_samples: int
    threshold_margin: float
    threshold: float | None
    score_version: str
    n_examples: int
    n_labelled: int
    n_correct: int
    n_demo: int
    n_real: int
    dataset_version: str
    dataset_hash: str
    coverage: float | None
    selective_risk: float | None
    curve: list
    weights: dict
    config: dict
    detail: str
    active: bool
    created_at: datetime


class ResolutionIn(BaseModel):
    action: str = Field(min_length=5, max_length=30)
    reason: str = Field(default="", max_length=4000)

    @field_validator("action")
    @classmethod
    def _known(cls, v: str) -> str:
        v = v.upper()
        if v not in RESOLUTION_ACTIONS:
            raise ValueError(f"action must be one of {', '.join(RESOLUTION_ACTIONS)}")
        return v

    @field_validator("reason")
    @classmethod
    def _needs_reason(cls, v: str) -> str:
        if len(v.strip()) < 3:
            raise ValueError("a justification of at least 3 characters is required")
        return v


class PredictionOut(_ORM):
    id: uuid.UUID
    review_id: uuid.UUID
    finding_id: uuid.UUID | None
    category: str
    predicted_label: str
    outcome: str
    calibrated: bool
    score: float
    threshold: float | None
    alpha: float | None
    score_version: str
    gates: list
    reasons: list
    evidence: dict
    features: dict
    explanation: str
    calibration_run_id: uuid.UUID | None
    calibration_version: str
    state: str
    human_action: str | None
    human_gold_label: str | None
    human_agreement: str | None
    human_reason: str
    labelled_example_id: uuid.UUID | None
    resolved_by: uuid.UUID | None
    resolved_at: datetime | None
    created_at: datetime
