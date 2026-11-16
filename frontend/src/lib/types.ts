// API types matching backend schemas exactly

export type Role = "ADMIN" | "EDITOR" | "REVIEWER" | "VIEWER";

export type ReviewStatus =
  | "QUEUED"
  | "EXTRACTING"
  | "LOADING_KNOWLEDGE"
  | "ANALYZING"
  | "RESOLVING"
  | "CORRECTING"
  | "AWAITING_REVIEW"
  | "COMPLETED"
  | "FAILED";

export type RiskLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type Decision = "APPROVE" | "REQUEST_CHANGES" | "REJECT";

export type FindingCategory =
  | "FACTUAL_CLAIM"
  | "BRAND_POLICY"
  | "TONE_TERMINOLOGY"
  | "VISUAL_IDENTITY"
  | "ACCESSIBILITY"
  | "CONFLICT";

export type Severity = "CRITICAL" | "MAJOR" | "MINOR" | "INFORMATIONAL";

export type FindingStatus =
  | "SUPPORTED"
  | "CONTRADICTED"
  | "UNSUPPORTED"
  | "OUTDATED"
  | "AMBIGUOUS"
  | "HUMAN_CONFIRMATION_REQUIRED"
  | "VIOLATION"
  | "NOT_APPLICABLE"
  | "INFO";

export type KnowledgeType =
  | "GUIDELINE"
  | "FACT"
  | "CLAIM"
  | "TERM"
  | "PROHIBITED_TERM"
  | "POLICY"
  | "VOICE_RULE"
  | "VISUAL_ASSET";

export type AgentStatus =
  | "PENDING"
  | "RUNNING"
  | "SUCCESS"
  | "FAILED"
  | "SKIPPED"
  | "NOT_APPLICABLE";

export type CorrectionStatus = "PENDING" | "ACCEPTED" | "REJECTED";
export type InputType = "TEXT" | "IMAGE" | "DOCUMENT" | "EMAIL" | "VIDEO" | "AUDIO";

export interface User {
  id: string;
  email: string;
  full_name: string;
}

export interface Membership {
  org_id: string;
  org_name: string;
  role: Role;
}

export interface MeResponse {
  user: User;
  memberships: Membership[];
}

export interface TokenResponse {
  access_token: string;
  token_type?: string;
}

export interface Organisation {
  id: string;
  name: string;
  slug: string;
}

export interface FileUploadResponse {
  id: string;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  purpose: string;
}

export interface KnowledgeSource {
  id: string;
  title: string;
  kind: string;
  /** QUEUED until the worker has read it, then PENDING, APPROVED, REJECTED or FAILED. */
  status: string;
  url: string;
  /** Why ingestion FAILED, in the worker's own sentence. Empty while there is nothing to report. */
  error: string;
  file_id: string | null;
  created_at: string;
}

export interface KnowledgeItem {
  id: string;
  type: KnowledgeType;
  title: string;
  body: string;
  structured: Record<string, unknown>;
  status: string;
  current_version: number;
  source_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeVersion {
  id: string;
  item_id: string;
  version: number;
  body: string;
  structured: Record<string, unknown>;
  change_note: string;
  superseded: boolean;
  created_at: string;
}

export interface BrandProfile {
  id: string;
  name: string;
  description: string;
  voice_tone: Record<string, string>;
  colors: string[];
}

export interface Review {
  id: string;
  content_version_id: string;
  status: ReviewStatus;
  risk: RiskLevel | null;
  decision: Decision | null;
  decision_reason: string | null;
  error: string | null;
  ai_mode: string;
  /** Names the stages that did not get a model answer, so an empty finding list is never read as
   *  an all-clear. Empty when every stage answered. */
  coverage_note: string;
  correlation_id: string;
  /** Roll-up of the selective-prediction pass. ACCEPT / REJECT / ABSTAIN, or null when the
   *  decision layer had not run for this review. It never replaces `decision`, the human verdict. */
  automated_decision: AutomatedDecision | null;
  selective_explanation: string;
  abstention_count: number;
  created_at: string;
  updated_at: string;
}

export type AutomatedDecision = "ACCEPT" | "REJECT" | "ABSTAIN";

export interface ReviewListItem extends Review {
  title: string;
  input_type: InputType;
  channel: string;
  version: number;
  /** Abstained conclusions in this review that no reviewer has resolved yet. */
  pending_abstentions: number;
}

export interface Evidence {
  id: string;
  knowledge_item_id: string | null;
  knowledge_version: number | null;
  source_location: Record<string, unknown>;
  excerpt: string;
  relation: string;
}

export interface ReviewFinding {
  id: string;
  agent_id: number;
  category: FindingCategory;
  severity: Severity;
  status: FindingStatus;
  confidence: number;
  original_text: string;
  source_location: Record<string, unknown>;
  explanation: string;
  policy_reference: Record<string, unknown> | null;
  suggested_correction: string | null;
  human_action_required: boolean;
  resolution_note: string | null;
  state: "ACTIVE" | "STALE" | "RETRACTED" | "SUPERSEDED";
  superseded_by: string | null;
  retraction_reason: string | null;
  evidence: Evidence[];
  /** Selective-prediction outcome for this conclusion; null means the layer did not judge it. */
  prediction?: Prediction | null;
}

export interface TraceAssumption {
  id: string;
  kind: string;
  statement: string;
  status: "ACTIVE" | "WITHDRAWN";
  basis: Record<string, unknown>;
  withdrawn_at: string | null;
  withdrawal_reason: string | null;
  held_at_as_of: boolean;
}

export interface TraceCitation {
  evidence_id: string;
  knowledge_item_id: string;
  title: string;
  type: string;
  item_status: string;
  pinned_version: number;
  current_version: number;
  superseded: boolean;
  relation: string;
  excerpt: string;
  source_location: Record<string, unknown>;
}

export interface FindingTrace {
  review_id: string;
  finding_id: string;
  as_of: string | null;
  conclusion_holds: boolean;
  derived_status_at_as_of: string;
  justification_tree: {
    justification_id: string;
    defeated_by: Record<string, unknown> | null;
    override_note: string | null;
    products: { all_of: { ref_type: string; id: string }[]; holds: boolean; missing_assumption_ids: string[] }[];
    holds: boolean;
  }[];
  assumptions: TraceAssumption[];
  citations: TraceCitation[];
  rule_history: {
    knowledge_item_id: string;
    title: string;
    versions: { version: number; change_note: string; superseded: boolean; cited: boolean; created_at: string | null }[];
  }[];
  graph_path: {
    nodes: { id: string; entity_type: string; ref_id: string | null; label: string }[];
    edges: { src: string; dst: string; relation: string; provenance: Record<string, unknown> }[];
  };
  produced_by: {
    agent_id: number;
    name: string;
    status: string;
    model: string | null;
    prompt_version: string;
    run_id: string;
    finished_at: string | null;
  } | null;
}

export interface CorrectionSuggestion {
  id: string;
  finding_id: string;
  original_text: string;
  suggested_text: string;
  explanation: string;
  status: CorrectionStatus;
}

export interface AgentRun {
  id: string;
  agent_id: number;
  name: string;
  status: AgentStatus;
  started_at: string | null;
  finished_at: string | null;
  attempts: number;
  error: string | null;
  model: string | null;
  tokens_in: number;
  tokens_out: number;
}

export interface ReviewDecision {
  id: string;
  decision: Decision;
  reason: string;
  override_critical: boolean;
  decided_by: string;
  created_at: string;
}

export interface ReviewDetail {
  review: Review;
  prediction: Prediction | null;
  content: {
    id: string;
    title: string;
    input_type: InputType;
    channel: string;
    content_type: string;
    audience: string;
    campaign: string;
    context: string;
    version: number;
    raw_text: string;
    canonical: Record<string, unknown>;
    file_id: string | null;
  };
  agents: AgentRun[];
  findings: ReviewFinding[];
  corrections: CorrectionSuggestion[];
  decisions: ReviewDecision[];
}

export interface GraphNode {
  id: string;
  entity_type: string;
  ref_id: string | null;
  label: string;
  properties: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
  provenance: Record<string, unknown>;
}

export interface GraphSnapshot {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface ImpactEvent {
  id: string;
  item_id: string;
  from_version: number;
  to_version: number;
  change_summary: string;
  severity: string;
  status: string;
  affected_count: number;
  created_at: string;
}

export interface DashboardSummary {
  reviews_by_status: Record<string, number>;
  reviews_by_risk: Record<string, number>;
  knowledge_by_status: Record<string, number>;
  pending_approvals: number;
  pending_knowledge_items: number;
  awaiting_human_review: number;
  open_impact_events: number;
  total_content_items: number;
  abstentions?: {
    abstained: number;
    pending: number;
    resolved: number;
    by_category: Partial<Record<FindingCategory, number>>;
  };
  recent_reviews: Array<{
    id: string;
    title: string;
    status: ReviewStatus;
    risk: RiskLevel | null;
    decision: Decision | null;
    created_at: string;
  }>;
  agents?: AgentHealth[];
}

/** One agent's most recent recorded run in this workspace. `provider_outcome` separates
 *  "the model answered" from "the model failed and the rules stood in" from "no model needed". */
export interface AgentHealth {
  agent_id: number;
  name: string;
  status: "SUCCESS" | "FAILED" | "RUNNING" | "NOT_APPLICABLE" | "NEVER_RAN";
  provider_outcome: "answered" | "failed" | "not_asked";
  model: string | null;
  error: string;
  review_id: string | null;
  ran_at: string | null;
}

export interface AuditEvent {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string;
  user_id: string;
  /** The actor's name, or "system" for a write no person made. */
  actor: string;
  /** The first 16 hex characters of the event's own SHA-256. */
  hash: string;
  payload: Record<string, unknown>;
  created_at: string;
}

/** `GET /api/v1/audit/verify` — the chain recomputed by the server, not asserted by the page. */
export interface ChainVerification {
  valid: boolean;
  checked: number;
  total: number;
  forks: Array<{ id: string; action: string; created_at: string }>;
  /** Set only when a recomputed hash did not match, and only to a marker when the chain forked. */
  broken_at?: string;
}

export interface Member {
  id: string;
  org_id: string;
  user_id: string;
  role: Role;
  email: string;
  full_name: string;
}

export interface RecurringIssue {
  category: FindingCategory;
  text: string;
  occurrences: number;
  reviews_affected: number;
}

// ─── Constraint-based minimal repair ─────────────────────────────────────────

export type RepairStatus =
  | "QUEUED"
  | "RUNNING"
  | "REPAIRABLE"
  | "NOT_REQUIRED"
  | "NO_FEASIBLE_REPAIR"
  | "VERIFICATION_FAILED"
  | "FAILED";

export interface RepairConstraint {
  id: string;
  category: "HARD" | "SOFT";
  kind: string;
  params: Record<string, unknown>;
  severity: string;
  priority: number;
  source_finding_id: string | null;
  source_knowledge: { item_id?: string; version?: number; type?: string; title?: string };
  explanation: string;
  segment_indexes: number[];
}

export interface RepairCandidate {
  text: string;
  source: string;
  rationale: string;
  hard_ok: boolean;
  hard_violations: string[];
  costs: Record<string, number>;
  cost_total: number;
}

export interface RepairSegment {
  index: number;
  text: string;
  char_start: number;
  char_end: number;
  is_cta: boolean;
  finding_ids: string[];
  constraint_ids: string[];
  options: RepairCandidate[];
  selected: number | null;
}

export interface RepairHardCheck {
  constraint_id: string;
  kind: string;
  passed: boolean;
  detail: string;
  policy?: string | null;
  explanation?: string;
}

export interface RepairChange {
  segment_index: number;
  original: string;
  replaced_with: string;
  constraint_ids: string[];
  finding_ids: string[];
  policy_refs: { item_id?: string; title?: string; type?: string }[];
  violations_addressed: string[];
  rationale: string;
  why_preferred: string;
  option_source: string;
  costs: Record<string, number>;
}

export interface RepairDiffHunk {
  op: "equal" | "insert" | "delete" | "replace";
  text?: string;
  original?: string;
  repaired?: string;
}

export interface RepairResult {
  id: string;
  review_id: string;
  status: RepairStatus;
  original_text: string;
  repaired_text: string;
  decomposition: {
    segments?: { index: number; text: string; char_start: number; char_end: number }[];
    intent?: string;
    tone?: string;
    cta_segment_indexes?: number[];
    cta_phrases?: string[];
    cta_source?: string;
    annotation_error?: string;
  };
  constraints: RepairConstraint[];
  segments: RepairSegment[];
  solver: { status: string; solver: string; objective?: number; selections?: Record<string, number>; reason?: string };
  verification: {
    hard?: RepairHardCheck[];
    hard_passed?: boolean;
    semantic?: { ran: boolean; passed?: boolean; note?: string; reasons?: string[]; new_unsupported_claims?: string[] };
    verified_compliant?: boolean;
  };
  explanation: RepairChange[];
  diff: RepairDiffHunk[];
  unresolved: string[];
  failure_reason: string | null;
  human_review_required: boolean;
  model: string | null;
  created_at: string;
  finished_at: string | null;
  error: string | null;
}

// ─── Calibrated selective prediction ──────────────────────────────────────────

export type PredictionOutcome = "ACCEPTED" | "REJECTED" | "ABSTAINED";
export type GoldLabel = "VIOLATION" | "CLEARED" | "AMBIGUOUS" | "INSUFFICIENT_EVIDENCE";
export type ExampleSource = "DEMO" | "IMPORTED" | "HUMAN_RESOLUTION";

export interface PredictionCitation {
  knowledge_item_id: string | null;
  version: number | null;
  excerpt: string;
  relation: string;
  title: string | null;
  type: string | null;
  status: string;
}

export interface PredictionEvidence {
  supporting: PredictionCitation[];
  conflicting: PredictionCitation[];
  context: PredictionCitation[];
  gaps: string[];
  unvalidated: number;
}

/** One automated conclusion plus the calibration it was measured against and, separately,
 *  whatever a human later decided. The automated fields are never rewritten by a resolution. */
export interface Prediction {
  id: string;
  review_id: string;
  finding_id: string | null;
  category: FindingCategory;
  predicted_label: "VIOLATION" | "CLEARED";
  outcome: PredictionOutcome;
  calibrated: boolean;
  score: number;
  threshold: number | null;
  alpha: number | null;
  score_version: string;
  gates: string[];
  reasons: string[];
  evidence: PredictionEvidence;
  features: Record<string, unknown>;
  explanation: string;
  calibration_run_id: string | null;
  calibration_version: string;
  state: "ACTIVE" | "SUPERSEDED";
  human_action: string | null;
  human_gold_label: GoldLabel | null;
  human_agreement: "CORRECT" | "INCORRECT" | null;
  human_reason: string;
  labelled_example_id: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  created_at: string;
  human_resolved: boolean;
}

export interface AbstentionQueueItem {
  id: string;
  review_id: string;
  finding_id: string | null;
  title: string;
  category: FindingCategory;
  predicted_label: "VIOLATION" | "CLEARED";
  outcome: PredictionOutcome;
  calibrated: boolean;
  score: number;
  threshold: number | null;
  alpha: number | null;
  gates: string[];
  reasons: string[];
  explanation: string;
  calibration_version: string;
  evidence_available: {
    supporting: PredictionCitation[];
    conflicting: PredictionCitation[];
    context: PredictionCitation[];
  };
  evidence_gaps: string[];
  finding: {
    severity: Severity;
    status: FindingStatus;
    original_text: string;
    explanation: string;
    human_action_required: boolean;
  } | null;
  review_status: ReviewStatus | null;
  review_decision: Decision | null;
  resolved: boolean;
  human_action: string | null;
  created_at: string;
}

export interface RiskCoveragePoint {
  threshold: number;
  evaluated: number;
  automated: number;
  abstained: number;
  coverage: number | null;
  abstention_rate: number | null;
  labelled_automated: number;
  errors_on_automated: number;
  selective_risk: number | null;
}

export interface CalibrationRun {
  id: string;
  category: FindingCategory;
  version: string;
  method: string;
  status: "VALID" | "INSUFFICIENT_DATA";
  alpha: number;
  min_samples: number;
  threshold_margin: number;
  threshold: number | null;
  score_version: string;
  n_examples: number;
  n_labelled: number;
  n_correct: number;
  n_demo: number;
  n_real: number;
  dataset_version: string;
  dataset_hash: string;
  coverage: number | null;
  selective_risk: number | null;
  curve: RiskCoveragePoint[];
  weights: Record<string, number>;
  config: Record<string, unknown>;
  detail: string;
  active: boolean;
  created_at: string;
  synthetic_only: boolean;
}

export interface EvaluationExample {
  id: string;
  category: FindingCategory;
  text: string;
  predicted_label: "VIOLATION" | "CLEARED";
  gold_label: GoldLabel;
  features: Record<string, unknown>;
  score: number;
  score_version: string;
  source: ExampleSource;
  dataset_version: string;
  finding_id: string | null;
  review_id: string | null;
  notes: string;
  active: boolean;
  created_at: string;
  automating_it_would_be: "correct" | "error" | "unlabelled";
}

export interface CategorySummary {
  category: FindingCategory;
  supported: boolean;
  calibration: {
    id: string;
    version: string;
    status: "VALID" | "INSUFFICIENT_DATA";
    method: string;
    threshold: number | null;
    alpha: number;
    min_samples: number;
    threshold_margin: number;
    score_version: string;
    dataset_version: string;
    dataset_hash: string;
    coverage: number | null;
    selective_risk: number | null;
    detail: string;
    calibration_size: number;
    labelled: number;
    correct: number;
    demo_examples: number;
    real_examples: number;
    curve: RiskCoveragePoint[];
    created_at: string;
  } | null;
  dataset: {
    examples: number;
    labelled: number;
    demo: number;
    human_resolutions: number;
    imported: number;
    score_version_mismatch: number;
  };
  measured: {
    evaluated: number;
    automated: number;
    abstained: number;
    coverage: number | null;
    abstention_rate: number | null;
    labelled_automated: number;
    errors_on_automated: number;
    selective_risk: number | null;
    unlabelled_automated: number;
    pending_abstentions: number;
    uncalibrated: number;
    by_outcome: Record<PredictionOutcome, number>;
    curve: RiskCoveragePoint[];
  };
  runs: number;
  latest_run_id: string | null;
  latest_run_status: "VALID" | "INSUFFICIENT_DATA" | null;
  latest_run_version: string | null;
  last_run_at: string | null;
}

export interface CalibrationSummary {
  supported: FindingCategory[];
  all_categories: FindingCategory[];
  method: {
    name: string;
    description: string;
    score_version: string;
    weights: Record<string, number>;
    gate_reasons: Record<string, string>;
    assumptions: string[];
  };
  config: {
    alpha: number;
    min_samples: number;
    threshold_margin: number;
    include_demo_by_default: boolean;
  };
  categories: CategorySummary[];
  queue: {
    abstained: number;
    pending: number;
    resolved: number;
    by_category: Partial<Record<FindingCategory, number>>;
  };
}

// ─── Deployment capabilities ──────────────────────────────────────────────────

export interface ModalityCapability {
  type: InputType;
  enabled: boolean;
  reason: string;
}

/** What the backend this UI talks to can actually do — see backend/app/api/v1/meta.py. */
export interface Capabilities {
  ffmpeg: boolean;
  whisper: boolean;
  ocr: boolean;
  ai_live: boolean;
  ai_requests_used: number;
  ai_requests_remaining: number;
  ai_output_tokens_used: number;
  ai_output_tokens_remaining: number;
  max_requests_per_review: number;
  max_output_tokens_per_review: number;
  embedding_provider: string;
  embedding_model: string;
  unindexed_knowledge: number;
  max_upload_mb: number;
  input_types: ModalityCapability[];
  media_alternative: string;
}

export interface IndexStatus {
  provider: string;
  model: string;
  dim: number;
  /** Approved knowledge versions retrieval is allowed to cite at all. */
  approved: number;
  /** Approved knowledge the configured provider has no vector for, so retrieval cannot cite it. */
  unindexed: number;
}

export interface ReindexResult {
  indexed: number;
  failed: number;
  last_error: string;
  remaining: number;
}
