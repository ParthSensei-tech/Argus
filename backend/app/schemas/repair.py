from pydantic import BaseModel, Field


class ConstraintRecord(BaseModel):
    """A Stage-B constraint derived from verification results + approved knowledge."""
    id: str
    category: str  # HARD | SOFT
    kind: str      # forbidden_term | stale_figure | unsupported_claim | must_change |
                   # must_contain | preserve_cta | minimize_edits | preserve_tone | ...
    params: dict = Field(default_factory=dict)
    severity: str = "MAJOR"
    priority: int = 0
    source_finding_id: str | None = None
    source_knowledge: dict = Field(default_factory=dict)  # item_id/version/title/type
    explanation: str = ""
    segment_indexes: list[int] = Field(default_factory=list)


class Candidate(BaseModel):
    text: str
    source: str = "llm"          # llm | deterministic | keep | remove
    rationale: str = ""
    hard_ok: bool = True
    hard_violations: list[str] = Field(default_factory=list)
    costs: dict = Field(default_factory=dict)
    cost_total: int = 0


class SegmentPlan(BaseModel):
    index: int
    text: str
    char_start: int
    char_end: int
    is_cta: bool = False
    finding_ids: list[str] = Field(default_factory=list)
    constraint_ids: list[str] = Field(default_factory=list)
    options: list[Candidate] = Field(default_factory=list)
    selected: int | None = None
    alternatives: list[dict] = Field(default_factory=list)  # runner-up costs for the explanation


class DecompositionLLM(BaseModel):
    """Stage-A semantic annotation; empty lists fall back to deterministic heuristics."""
    intent: str = ""
    tone: str = ""
    cta_segment_indexes: list[int] = Field(default_factory=list)
    cta_phrases: list[str] = Field(default_factory=list)


class CandidateLLMItem(BaseModel):
    segment_index: int
    text: str
    rationale: str = ""
    preserves_cta: bool = True
    introduces_new_claims: bool = False


class CandidatesLLM(BaseModel):
    candidates: list[CandidateLLMItem] = Field(default_factory=list)


class SemanticVerificationLLM(BaseModel):
    passed: bool = True
    meaning_preserved: bool = True
    intent_preserved: bool = True
    cta_preserved: bool = True
    terminology_ok: bool = True
    tone_ok: bool = True
    new_unsupported_claims: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class ChangeExplanation(BaseModel):
    """Stage-F per-change record."""
    segment_index: int
    original: str
    replaced_with: str
    constraint_ids: list[str] = Field(default_factory=list)
    finding_ids: list[str] = Field(default_factory=list)
    policy_refs: list[dict] = Field(default_factory=list)  # knowledge item_id/version/title
    violations_addressed: list[str] = Field(default_factory=list)
    rationale: str = ""
    why_preferred: str = ""


class RepairOut(BaseModel):
    id: str
    review_id: str
    status: str
    original_text: str
    repaired_text: str
    decomposition: dict
    constraints: list
    segments: list
    solver: dict
    verification: dict
    explanation: list
    diff: list
    unresolved: list
    failure_reason: str | None = None
    human_review_required: bool
    model: str | None = None
    created_at: str
    finished_at: str | None = None
    error: str | None = None

    class Config:
        from_attributes = True
