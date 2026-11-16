import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.schemas.enums import Decision, KnowledgeType, Role


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FileOut(ORMModel):
    id: uuid.UUID
    filename: str
    mime: str
    size_bytes: int
    sha256: str
    purpose: str


class SourceCreate(BaseModel):
    title: str = Field(min_length=1, max_length=400)
    # Every free-text field below is bounded at its column width: Postgres rejects an over-long
    # value with a DataError (a 500), while SQLite truncates it silently — so the only place a
    # submitter can be told the truth is here, where a 422 names the field.
    kind: str = Field(default="DOCUMENT", max_length=20)
    file_id: uuid.UUID | None = None


class UrlSourceCreate(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    title: str = Field(default="", max_length=400)


class SourceOut(ORMModel):
    id: uuid.UUID
    title: str
    kind: str
    status: str
    url: str = ""
    error: str = ""
    file_id: uuid.UUID | None
    created_at: datetime


class ItemCreate(BaseModel):
    type: KnowledgeType
    title: str = Field(min_length=1, max_length=400)
    body: str = Field(default="", max_length=20000)
    structured: dict = Field(default_factory=dict)
    source_id: uuid.UUID | None = None


class ItemOut(ORMModel):
    id: uuid.UUID
    type: str
    title: str
    body: str
    structured: dict
    status: str
    current_version: int
    source_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class VersionCreate(BaseModel):
    body: str = Field(max_length=20000)
    structured: dict | None = None
    change_note: str = Field(min_length=1, max_length=900)


class VersionOut(ORMModel):
    id: uuid.UUID
    item_id: uuid.UUID
    version: int
    body: str
    structured: dict
    change_note: str
    superseded: bool
    created_at: datetime


class BrandProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="", max_length=4000)
    voice_tone: dict = Field(default_factory=dict)
    colors: list[str] = Field(default_factory=list, max_length=32)


class BrandProfileOut(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    voice_tone: dict
    colors: list


class ReviewCreate(BaseModel):
    title: str = Field(min_length=1, max_length=400)
    input_type: str = Field(max_length=20)
    raw_text: str = Field(default="", max_length=100000)
    file_id: uuid.UUID | None = None
    channel: str = Field(default="", max_length=80)
    content_type: str = Field(default="", max_length=80)
    audience: str = Field(default="", max_length=120)
    campaign: str = Field(default="", max_length=120)
    context: str = Field(default="", max_length=4000)


class ReviewOut(ORMModel):
    id: uuid.UUID
    content_version_id: uuid.UUID
    status: str
    risk: str | None
    decision: str | None
    decision_reason: str | None
    error: str | None
    coverage_note: str = ""
    ai_mode: str
    correlation_id: str
    automated_decision: str | None = None
    selective_explanation: str = ""
    abstention_count: int = 0
    created_at: datetime
    updated_at: datetime


class EvidenceOut(ORMModel):
    id: uuid.UUID
    knowledge_item_id: uuid.UUID | None
    knowledge_version: int | None
    source_location: dict
    excerpt: str
    relation: str


class FindingOut(ORMModel):
    id: uuid.UUID
    agent_id: int
    category: str
    severity: str
    status: str
    confidence: float
    original_text: str
    source_location: dict
    explanation: str
    policy_reference: dict | None
    suggested_correction: str | None
    human_action_required: bool
    resolution_note: str | None
    state: str
    superseded_by: uuid.UUID | None
    retraction_reason: str | None


class CorrectionOut(ORMModel):
    id: uuid.UUID
    finding_id: uuid.UUID
    original_text: str
    suggested_text: str
    explanation: str
    status: str


class AgentRunOut(ORMModel):
    id: uuid.UUID
    agent_id: int
    name: str
    status: str
    started_at: datetime | None
    finished_at: datetime | None
    attempts: int
    error: str | None
    model: str | None
    tokens_in: int
    tokens_out: int
    # "answered" | "failed" | "not_asked": whether this stage got a model answer at all. The
    # review detail screen needs it separately from `model`, because a stage can report rule
    # findings and a model answer in the same run.
    provider_outcome: str = "not_asked"


class DecisionIn(BaseModel):
    decision: Decision
    # The reason is the audit justification an override stands on; it is stored verbatim, so it gets
    # the same finite bound as every other reviewer input.
    reason: str = Field(default="", max_length=4000)
    override_critical: bool = False


class RerunIn(BaseModel):
    raw_text: str | None = Field(default=None, max_length=100000)


class MemberIn(BaseModel):
    # EmailStr, not str: a typo'd address is a 422 here rather than a 404 the admin has to decode.
    email: EmailStr = Field(max_length=255)
    role: Role


class MemberRoleIn(BaseModel):
    """A role change names no email: the member being patched already identifies the user."""
    role: Role


class MemberOut(ORMModel):
    id: uuid.UUID
    org_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    # Carried so a team screen can show people rather than UUIDs. A membership always has its user,
    # so these have defaults only to keep the model constructible from a bare ORM row.
    email: str = ""
    full_name: str = ""


class ImpactEventOut(ORMModel):
    id: uuid.UUID
    item_id: uuid.UUID
    from_version: int
    to_version: int
    change_summary: str
    severity: str
    status: str
    affected_count: int
    created_at: datetime