// Argus API client — all endpoints match the actual backend routes
import type {
  AbstentionQueueItem,
  AuditEvent,
  BrandProfile,
  CalibrationRun,
  CalibrationSummary,
  Capabilities,
  ChainVerification,
  CorrectionSuggestion,
  DashboardSummary,
  EvaluationExample,
  FileUploadResponse,
  FindingTrace,
  GraphNode,
  GraphSnapshot,
  ImpactEvent,
  IndexStatus,
  KnowledgeItem,
  KnowledgeSource,
  KnowledgeVersion,
  MeResponse,
  Member,
  Organisation,
  Prediction,
  RecurringIssue,
  ReindexResult,
  RepairResult,
  Role,
  Review,
  ReviewDetail,
  ReviewListItem,
  TokenResponse,
} from "@/lib/types";

// ─── Token / Org helpers ──────────────────────────────────────────────────────

const TOKEN_KEY = "argus_token";
const ORG_KEY = "argus_org_id";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}
export function setToken(t: string): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(TOKEN_KEY, t);
}
export function clearToken(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(ORG_KEY);
}
export function getStoredOrgId(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(ORG_KEY);
}
export function setStoredOrgId(id: string): void {
  localStorage.setItem(ORG_KEY, id);
}

// ─── Core fetch ───────────────────────────────────────────────────────────────

const BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public detail?: unknown,
    /** Seconds the server asked us to wait, when it said (429 and 503 do). */
    public retryAfterSeconds: number | null = null
  ) {
    super(message);
    this.name = "ApiError";
  }

  /** A request that never reached the app: offline, DNS, refused, or timed out in the browser. */
  get isNetworkError(): boolean {
    return this.status === 0;
  }

  get isUnauthorized(): boolean {
    return this.status === 401;
  }
}

type SessionExpiredHandler = () => void;
let onSessionExpired: SessionExpiredHandler | null = null;

/**
 * Tell the app that the stored token no longer works.
 *
 * Every screen that fetches would otherwise render its own error, and a reviewer left on a stale
 * tab sees a wall of "HTTP 401" instead of one explanation and a path back in. The provider
 * registers the handler once; nothing else has to know the session died.
 */
export function setSessionExpiredHandler(handler: SessionExpiredHandler | null): void {
  onSessionExpired = handler;
}

/** A 401 here means "wrong password", not "your session died" — the difference matters to the user. */
const CREDENTIAL_PATHS = new Set([
  "/api/v1/auth/login",
  "/api/v1/auth/demo-login",
  "/api/v1/auth/register",
]);

export async function apiFetch<T = unknown>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const orgId = getStoredOrgId();
  const hdrs: Record<string, string> = {
    ...(options.headers as Record<string, string>),
  };
  if (token) hdrs["Authorization"] = `Bearer ${token}`;
  if (orgId) hdrs["X-Org-Id"] = orgId;
  if (!(options.body instanceof FormData)) hdrs["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { ...options, headers: hdrs });
  } catch {
    throw new ApiError(0, "The Argus API could not be reached.");
  }

  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    let detail: unknown;
    try {
      const j = await res.json();
      detail = j;
      if (typeof j?.detail === "string") msg = j.detail;
      else if (Array.isArray(j?.detail))
        msg = j.detail.map((e: { msg: string }) => e.msg).join("; ");
    } catch {
      /* ignore */
    }
    const retryAfter = Number(res.headers.get("retry-after"));
    if (res.status === 401 && token && !CREDENTIAL_PATHS.has(path)) onSessionExpired?.();
    throw new ApiError(
      res.status,
      msg,
      detail,
      Number.isFinite(retryAfter) ? retryAfter : null
    );
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

// ─── Auth ─────────────────────────────────────────────────────────────────────

export async function login(email: string, password: string): Promise<TokenResponse> {
  return apiFetch<TokenResponse>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export async function demoLogin(role: "admin" | "reviewer" | "editor" = "admin"): Promise<TokenResponse> {
  return apiFetch<TokenResponse>("/api/v1/auth/demo-login", {
    method: "POST",
    body: JSON.stringify({ role }),
  });
}

export async function register(
  email: string,
  password: string,
  full_name: string
): Promise<TokenResponse> {
  return apiFetch<TokenResponse>("/api/v1/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password, full_name }),
  });
}

export async function me(): Promise<MeResponse> {
  return apiFetch<MeResponse>("/api/v1/auth/me");
}

export async function createOrg(name: string): Promise<Organisation> {
  return apiFetch<Organisation>("/api/v1/auth/orgs", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

// ─── Files ────────────────────────────────────────────────────────────────────

export async function uploadFile(file: File, purpose: string): Promise<FileUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  form.append("purpose", purpose);
  return apiFetch<FileUploadResponse>("/api/v1/files/upload", {
    method: "POST",
    body: form,
  });
}

export async function getFileUrl(fileId: string): Promise<{ url: string }> {
  const r = await apiFetch<{ url: string }>(`/api/v1/files/${fileId}/url`);
  // Local-storage signed URLs are relative to the API host, not the frontend origin.
  return { url: r.url.startsWith("/") ? `${BASE}${r.url}` : r.url };
}

// ─── Knowledge Sources ────────────────────────────────────────────────────────

export async function listSources(): Promise<KnowledgeSource[]> {
  return apiFetch<KnowledgeSource[]>("/api/v1/knowledge/sources");
}
export async function getSource(id: string) {
  return apiFetch(`/api/v1/knowledge/sources/${id}`);
}
export async function createSource(title: string, kind: string, file_id?: string): Promise<KnowledgeSource> {
  return apiFetch<KnowledgeSource>("/api/v1/knowledge/sources", {
    method: "POST",
    body: JSON.stringify({ title, kind, file_id }),
  });
}
export async function createUrlSource(url: string, title = ""): Promise<KnowledgeSource> {
  return apiFetch<KnowledgeSource>("/api/v1/knowledge/sources/url", {
    method: "POST",
    body: JSON.stringify({ url, title }),
  });
}
export async function approveSource(id: string): Promise<KnowledgeSource> {
  return apiFetch<KnowledgeSource>(`/api/v1/knowledge/sources/${id}/approve`, { method: "POST" });
}
export async function rejectSource(id: string): Promise<KnowledgeSource> {
  return apiFetch<KnowledgeSource>(`/api/v1/knowledge/sources/${id}/reject`, { method: "POST" });
}

// ─── Knowledge Items ──────────────────────────────────────────────────────────

export async function listItems(params?: { status?: string; type?: string }): Promise<KnowledgeItem[]> {
  const q = params
    ? "?" + Object.entries(params).filter(([, v]) => v).map(([k, v]) => `${k}=${v}`).join("&")
    : "";
  return apiFetch<KnowledgeItem[]>(`/api/v1/knowledge/items${q}`);
}
export async function getItem(id: string) {
  return apiFetch(`/api/v1/knowledge/items/${id}`);
}
export async function createItem(payload: Record<string, unknown>): Promise<KnowledgeItem> {
  return apiFetch<KnowledgeItem>("/api/v1/knowledge/items", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export async function approveItem(id: string): Promise<KnowledgeItem> {
  return apiFetch<KnowledgeItem>(`/api/v1/knowledge/items/${id}/approve`, { method: "POST" });
}
export async function rejectItem(id: string): Promise<KnowledgeItem> {
  return apiFetch<KnowledgeItem>(`/api/v1/knowledge/items/${id}/reject`, { method: "POST" });
}
export async function createVersion(id: string, payload: Record<string, unknown>): Promise<KnowledgeVersion> {
  return apiFetch<KnowledgeVersion>(`/api/v1/knowledge/items/${id}/versions`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export async function listVersions(id: string): Promise<KnowledgeVersion[]> {
  return apiFetch<KnowledgeVersion[]>(`/api/v1/knowledge/items/${id}/versions`);
}

// ─── Brand Profile ────────────────────────────────────────────────────────────

export async function getBrandProfile(): Promise<BrandProfile | null> {
  return apiFetch<BrandProfile | null>("/api/v1/knowledge/brand-profile");
}
export async function updateBrandProfile(payload: Partial<BrandProfile>): Promise<BrandProfile> {
  return apiFetch<BrandProfile>("/api/v1/knowledge/brand-profile", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

// ─── Reviews ─────────────────────────────────────────────────────────────────

export async function listReviews(params?: { status?: string; limit?: number }): Promise<ReviewListItem[]> {
  const q = params
    ? "?" + Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => `${k}=${v}`).join("&")
    : "";
  return apiFetch<ReviewListItem[]>(`/api/v1/reviews${q}`);
}
export async function createReview(payload: Record<string, unknown>): Promise<Review> {
  return apiFetch<Review>("/api/v1/reviews", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export async function getReview(id: string): Promise<ReviewDetail> {
  return apiFetch<ReviewDetail>(`/api/v1/reviews/${id}`);
}
export async function getFindingTrace(reviewId: string, findingId: string, asOf?: string): Promise<FindingTrace> {
  const q = asOf ? `?as_of=${encodeURIComponent(asOf)}` : "";
  return apiFetch<FindingTrace>(`/api/v1/reviews/${reviewId}/findings/${findingId}/trace${q}`);
}
export async function rerunReview(id: string, raw_text?: string): Promise<Review> {
  return apiFetch<Review>(`/api/v1/reviews/${id}/rerun`, {
    method: "POST",
    body: JSON.stringify({ raw_text }),
  });
}
export async function decideCorrection(
  review_id: string,
  correction_id: string,
  accept: boolean
): Promise<CorrectionSuggestion> {
  return apiFetch<CorrectionSuggestion>(
    `/api/v1/reviews/${review_id}/corrections/${correction_id}?accept=${accept}`,
    { method: "POST" }
  );
}
export async function decideReview(
  review_id: string,
  payload: { decision: string; reason?: string; override_critical?: boolean }
): Promise<Review> {
  return apiFetch<Review>(`/api/v1/reviews/${review_id}/decision`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ─── Constraint-based minimal repair ─────────────────────────────────────────

export async function startRepair(review_id: string): Promise<RepairResult> {
  return apiFetch<RepairResult>(`/api/v1/reviews/${review_id}/repair`, { method: "POST" });
}
export async function getRepair(review_id: string): Promise<RepairResult> {
  return apiFetch<RepairResult>(`/api/v1/reviews/${review_id}/repair`);
}

// ─── Calibrated selective prediction ─────────────────────────────────────────

export async function getCalibrationSummary(): Promise<CalibrationSummary> {
  return apiFetch<CalibrationSummary>("/api/v1/calibration/summary");
}
export async function listAbstentions(params?: {
  limit?: number;
  unresolved_only?: boolean;
}): Promise<{ items: AbstentionQueueItem[]; total: number; counts: CalibrationSummary["queue"] }> {
  const q = params
    ? "?" + Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => `${k}=${v}`).join("&")
    : "";
  return apiFetch(`/api/v1/calibration/abstentions${q}`);
}
export async function listReviewPredictions(review_id: string): Promise<{ items: Prediction[] }> {
  return apiFetch(`/api/v1/calibration/predictions?review_id=${review_id}`);
}
export async function resolveAbstention(
  review_id: string,
  prediction_id: string,
  payload: { action: "FINDING_UPHELD" | "FINDING_OVERTURNED" | "EVIDENCE_REQUESTED"; reason: string }
): Promise<Prediction> {
  return apiFetch<Prediction>(`/api/v1/reviews/${review_id}/predictions/${prediction_id}/resolve`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export async function listCalibrationRuns(category?: string): Promise<{ items: CalibrationRun[] }> {
  const q = category ? `?category=${category}` : "";
  return apiFetch(`/api/v1/calibration/runs${q}`);
}
export async function runCalibration(payload: {
  category: string;
  alpha?: number;
  min_samples?: number;
  threshold_margin?: number;
  dataset_version?: string;
  include_demo?: boolean;
}): Promise<CalibrationRun> {
  return apiFetch<CalibrationRun>("/api/v1/calibration/runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
export async function activateCalibration(run_id: string, confirm_uncalibrated = false): Promise<CalibrationRun> {
  return apiFetch<CalibrationRun>(
    `/api/v1/calibration/runs/${run_id}/activate?confirm_uncalibrated=${confirm_uncalibrated}`,
    { method: "POST" }
  );
}
export async function listEvaluationExamples(params?: {
  category?: string;
  source?: string;
  active_only?: boolean;
  limit?: number;
}): Promise<{ items: EvaluationExample[]; total: number }> {
  const q = params
    ? "?" + Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${v}`).join("&")
    : "";
  return apiFetch(`/api/v1/calibration/examples${q}`);
}
export async function addEvaluationExample(payload: {
  category: string;
  gold_label: string;
  predicted_label?: string;
  text?: string;
  features?: Record<string, unknown>;
  source?: string;
  notes?: string;
}): Promise<EvaluationExample> {
  return apiFetch<EvaluationExample>("/api/v1/calibration/examples", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
/** Retire a case (active: false) or correct its label. Either one moves the dataset version, which
 *  is the point: a calibration run names the dataset it was fitted from. */
export async function patchEvaluationExample(
  example_id: string,
  payload: { gold_label?: string; features?: Record<string, unknown>; notes?: string; active?: boolean }
): Promise<EvaluationExample> {
  return apiFetch<EvaluationExample>(`/api/v1/calibration/examples/${example_id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}
export async function seedDemoDataset(category?: string): Promise<{
  created: number;
  categories: string[];
  dataset_version: string;
  synthetic: boolean;
  note: string;
}> {
  const q = category ? `?category=${category}` : "";
  return apiFetch(`/api/v1/calibration/demo-dataset${q}`, { method: "POST" });
}

// ─── Graph ────────────────────────────────────────────────────────────────────
export async function getGraph(search?: string): Promise<GraphSnapshot> {
  const q = search ? `?search=${encodeURIComponent(search)}` : "";
  return apiFetch<GraphSnapshot>(`/api/v1/knowledge-graph${q}`);
}
export async function getNode(id: string): Promise<{ node: GraphNode; edges: GraphEdge[] }> {
  return apiFetch(`/api/v1/knowledge-graph/nodes/${id}`);
}
export async function getNodeDependencies(id: string) {
  return apiFetch(`/api/v1/knowledge-graph/nodes/${id}/dependencies`);
}
export async function getImpactDetail(event_id: string) {
  return apiFetch(`/api/v1/knowledge-graph/impact/${event_id}`);
}

// ─── Impact Events ────────────────────────────────────────────────────────────

export async function listImpactEvents(): Promise<ImpactEvent[]> {
  return apiFetch<ImpactEvent[]>("/api/v1/impact-events");
}
export async function reassessImpact(id: string): Promise<ImpactEvent> {
  return apiFetch<ImpactEvent>(`/api/v1/impact-events/${id}/reassess`, { method: "POST" });
}
/** Close an impact event after its reassessment has been read. The server stamps the time; the UI
 *  must not pretend a re-run alone resolved it. */
export async function resolveImpactEvent(id: string): Promise<ImpactEvent> {
  return apiFetch<ImpactEvent>(`/api/v1/impact-events/${id}/resolve`, { method: "POST" });
}

// ─── Dashboard ────────────────────────────────────────────────────────────────

export async function getDashboardSummary(): Promise<DashboardSummary> {
  return apiFetch<DashboardSummary>("/api/v1/dashboard/summary");
}
export async function getRecurringIssues(): Promise<RecurringIssue[]> {
  return apiFetch<RecurringIssue[]>("/api/v1/dashboard/recurring-issues");
}

// ─── Audit ────────────────────────────────────────────────────────────────────

export async function getAuditLog(params?: { limit?: number; entity_type?: string }): Promise<AuditEvent[]> {
  const q = params
    ? "?" + Object.entries(params).filter(([, v]) => v !== undefined).map(([k, v]) => `${k}=${v}`).join("&")
    : "";
  return apiFetch<AuditEvent[]>(`/api/v1/audit${q}`);
}
/** Recompute the hash chain on the server. The audit screen's claim of integrity is only as good
 *  as this call: nothing less than a recomputation earns the word "verified". */
export async function verifyAuditChain(): Promise<ChainVerification> {
  return apiFetch<ChainVerification>("/api/v1/audit/verify");
}

// ─── Team / organisation membership ───────────────────────────────────────────

export async function listMembers(): Promise<Member[]> {
  return apiFetch<Member[]>("/api/v1/members");
}
export async function addMember(email: string, role: Role): Promise<Member> {
  return apiFetch<Member>("/api/v1/members", {
    method: "POST",
    body: JSON.stringify({ email, role }),
  });
}
export async function setMemberRole(memberId: string, role: Role): Promise<Member> {
  return apiFetch<Member>(`/api/v1/members/${memberId}`, {
    method: "PATCH",
    body: JSON.stringify({ role }),
  });
}
export async function removeMember(memberId: string): Promise<{ removed: boolean }> {
  return apiFetch<{ removed: boolean }>(`/api/v1/members/${memberId}`, { method: "DELETE" });
}

// ─── Deployment capabilities ──────────────────────────────────────────────────

/** What this backend can actually do. Screens offer only what it reports, so a modality the
 *  host cannot run is a disabled tab with a reason rather than a review that silently warns. */
export async function getCapabilities(): Promise<Capabilities> {
  return apiFetch<Capabilities>("/api/v1/meta/capabilities");
}

export async function getIndexStatus(): Promise<IndexStatus> {
  return apiFetch<IndexStatus>("/api/v1/knowledge/index-status");
}

export async function reindexKnowledge(batch = 50): Promise<ReindexResult> {
  return apiFetch<ReindexResult>(`/api/v1/knowledge/reindex?batch=${batch}`, { method: "POST" });
}

// Re-export GraphEdge type for graph components
export type GraphEdge = {
  id: string;
  source: string;
  target: string;
  relation: string;
  provenance: Record<string, unknown>;
};
