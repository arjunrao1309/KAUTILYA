// KAUTILYA — Analyst Workstation API client.
// Cookie-authenticated (kautilya_analyst) against the FastAPI backend under /api/v1.

export interface Analyst {
  id: string;
  username: string;
  display_name: string;
  role: string;
  jurisdiction: string | null;
  clearance: number;
}

export interface OverviewCounts {
  submissions: number;
  processed: number;
  dossiers: number;
  evidence: number;
  open_links: number;
  flood_alerts: number;
  osint_items: number;
}

export interface RecentDossier {
  id: string;
  title: string;
  status: string;
  version: number;
  updated_at: string | null;
}

export interface RecentSubmission {
  id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  category_label: string | null;
  status: string;
  channel: string;
  created_at: string | null;
}

export interface ProviderRow {
  name: string;
  configured: boolean;
  kind: string;
  text_model?: string | null;
  vision?: boolean;
  audio?: boolean;
}

export interface EmbeddingInfo {
  backend: string;
  model: string;
  dim: number;
  fallback_model?: string;
}

export interface VectorStoreInfo {
  backend: string;
  available?: boolean;
  collection?: string;
}

export interface Overview {
  counts: OverviewCounts;
  recent_dossiers: RecentDossier[];
  recent_submissions: RecentSubmission[];
  llm_provider: string;
  llm_enabled: boolean;
  llm_model?: string | null;
  embedding?: EmbeddingInfo | null;
  vector_store?: VectorStoreInfo | null;
  capabilities?: Record<string, unknown> | null;
  providers?: ProviderRow[] | null;
}

export interface AiTrace {
  provider: string;
  model_id: string;
  prompt_version: string;
  latency_ms: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  is_fallback: boolean;
  fallback_reason: string | null;
}

export interface DossierSummary {
  id: string;
  title: string;
  status: string;
  classification: string;
  version: number;
  created_at: string;
  updated_at: string;
  submission_count: number;
  evidence_count: number;
  primary_category: string | null;
  primary_category_label: string | null;
  locations: string[];
  max_link_score: number;
}

export interface DossierList {
  items: DossierSummary[];
  total: number;
}

export interface SubmissionRow {
  id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  category_label: string | null;
  status: string;
  channel: string;
  incident_at: string | null;
  incident_location: string | null;
  evidence_count: number;
}

export interface EvidenceRow {
  id: string;
  submission_id: string;
  submission_reference: string | null;
  kind: string;
  media_type: string;
  original_filename: string | null;
  size_bytes: number;
  sha256_prefix: string;
  caption: string | null;
}

export interface FloodAlert {
  id: string;
  created_at: string;
  location: string | null;
  count: number;
  assessment: string;
  submission_ids: string[];
}

export interface CorroborationRow {
  link_id: string;
  a: string;
  b: string;
  a_reference: string | null;
  b_reference: string | null;
  score: number;
  status: string;
  signals: Record<string, unknown>;
}

export interface TimelineEvent {
  submission_id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  incident_at: string | null;
  location: string | null;
  admiralty?: string;
  source_grade?: string;
  information_grade?: string;
}

export interface SourceRating {
  submission_id: string;
  reference_code: string | null;
  channel: string;
  source_grade: string;
  source_label: string;
  source_basis?: string;
  information_grade: string;
  information_label: string;
  code: string;
}

export interface MapPoint {
  submission_id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  category_label: string | null;
  incident_at: string | null;
  location: string | null;
  place: string;
  latitude: number;
  longitude: number;
}

export interface DossierContent {
  schema?: string;
  counts?: { submissions?: number; evidence?: number; entities?: number };
  categories?: { category: string; label: string; count: number }[];
  locations?: string[];
  timeline?: TimelineEvent[];
  entities?: { entity_id?: string; type: string; label: string; mentions: number }[];
  evidence_index?: {
    evidence_id: string;
    submission_id: string;
    kind: string;
    media_type: string;
    original_filename: string | null;
    size_bytes: number;
    sha256_prefix: string;
  }[];
  corroboration?: CorroborationRow[];
  open_questions?: string[];
  source_ratings?: SourceRating[];
  map_points?: MapPoint[];
  map_centre?: { latitude: number; longitude: number } | null;
  signature?: string;
}

export interface DossierDetail extends DossierSummary {
  scope: string | null;
  summary: string | null;
  content: DossierContent;
  submissions: SubmissionRow[];
  evidence: EvidenceRow[];
  flood_alerts: FloodAlert[];
}

export interface DebriefResult {
  dossier_id: string;
  narrative: string;
  model: string;
  generated_by: "llm" | "offline" | string;
  generated_at: string;
  citations: Record<string, unknown>[];
  trace?: AiTrace | null;
  retrieved?: number;
  citation_tokens?: string[];
}

export interface ChatSource {
  kind: string;
  ref: string;
  title: string;
  snippet: string;
  citation?: string | null;
  timestamp_start?: number | null;
  page_number?: number | null;
  score?: number | null;
  is_synthetic?: boolean;
}

export interface ChatResult {
  reply: string;
  sources: ChatSource[];
  model: string;
  generated_by: string;
  trace?: AiTrace | null;
  citation_tokens?: string[];
}

// ---- evidence laboratory (Phase 3) -----------------------------------------
export interface Observation {
  id: string;
  observation_code?: string | null;
  evidence_id: string;
  submission_id: string;
  reference_code: string | null;
  modality: string;
  observation_type: string;
  media_type: string;
  timestamp_start: number | null;
  timestamp_end: number | null;
  page_number: number | null;
  observation_text: string;
  extraction_method: string;
  extraction_engine: string;
  epistemic_class?: "detection" | "interpretation" | "identification" | string;
  processing_version?: string;
  confidence: number | null;
  review_status: string;
  is_synthetic: boolean;
  source_sha256?: string | null;
  derivative_keys: string[];
  data: Record<string, unknown>;
}

export interface LabClaim {
  id: string;
  submission_id: string;
  reference_code: string | null;
  text: string;
  claim_type: string;
  source_modality: string;
  stated_certainty: string | null;
  status: string;
}

export interface ProcessingStep {
  stage: string;
  at: string | null;
  engine: string | null;
  detail: string | null;
}

export interface LabEvidence {
  id: string;
  submission_id: string;
  reference_code: string | null;
  kind: string;
  media_type: string;
  original_filename: string | null;
  size_bytes: number;
  sha256_prefix: string;
  full_sha256?: string | null;
  has_video: boolean;
  has_audio: boolean;
  has_pdf?: boolean;
  frame_keys: string[];
  thumbnail_key: string | null;
  ingested_at?: string | null;
  observation_count?: number;
  processing_history?: ProcessingStep[];
}

export interface SourceDependency {
  kind: string;
  value: string;
  submission_ids: string[];
  references: string[];
}

export interface Laboratory {
  dossier_id: string;
  observations: Observation[];
  claims: LabClaim[];
  evidence: LabEvidence[];
  source_dependencies: SourceDependency[];
  contradictions: string[];
  counts: Record<string, number>;
}

export interface OsintResult {
  enabled: boolean;
  run_id: string;
  query: string;
  count: number;
  items: Record<string, unknown>[];
  submission_id: string | null;
  notice: string | null;
}

export interface LinkDecisionResult {
  link_id: string;
  status: string;
  decided_by: string | null;
}

const API = "/api/v1";

function extractMessage(status: number, data: unknown, raw: string): string {
  const detail = (data as { detail?: unknown } | null)?.detail;

  if (typeof detail === "string") {
    return detail;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: { loc?: (string | number)[]; msg?: string }) => {
        const location = item.loc?.slice(1).join(".");
        return location ? `${location}: ${item.msg}` : item.msg;
      })
      .filter(Boolean);
    return messages.join(" | ") || "Invalid input.";
  }

  if (typeof (data as { message?: unknown } | null)?.message === "string") {
    return (data as { message: string }).message;
  }

  return raw || `Request failed with status ${status}.`;
}

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API}${endpoint}`, {
      ...options,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...options.headers,
      },
    });
  } catch (error) {
    if (error instanceof TypeError) {
      throw new Error(
        `Cannot reach the KAUTILYA backend (${API}${endpoint}). ` +
          "Confirm FastAPI is running on http://127.0.0.1:8000 and the Vite proxy is active.",
      );
    }
    throw error;
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const raw = await response.text();
  let data: unknown = null;
  try {
    data = raw ? JSON.parse(raw) : null;
  } catch {
    data = null;
  }

  if (!response.ok) {
    throw new Error(extractMessage(response.status, data, raw));
  }

  return data as T;
}

// ---- session ---------------------------------------------------------------
export function loginAnalyst(username: string, password: string): Promise<Analyst> {
  return request<Analyst>("/analyst/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function logoutAnalyst(): Promise<void> {
  return request<void>("/analyst/logout", { method: "POST" });
}

export function getCurrentAnalyst(): Promise<Analyst> {
  return request<Analyst>("/analyst/me");
}

// ---- overview --------------------------------------------------------------
export function getOverview(): Promise<Overview> {
  return request<Overview>("/analyst/overview");
}

// ---- dossiers --------------------------------------------------------------
export function listDossiers(): Promise<DossierList> {
  return request<DossierList>("/dossiers");
}

export function getDossier(dossierId: string): Promise<DossierDetail> {
  return request<DossierDetail>(`/dossiers/${encodeURIComponent(dossierId)}`);
}

export function generateDebrief(dossierId: string, focus: string | null): Promise<DebriefResult> {
  return request<DebriefResult>(`/dossiers/${encodeURIComponent(dossierId)}/debrief`, {
    method: "POST",
    body: JSON.stringify({ focus }),
  });
}

export function sendChat(
  dossierId: string,
  message: string,
  history: { role: string; content: string }[],
): Promise<ChatResult> {
  return request<ChatResult>(`/dossiers/${encodeURIComponent(dossierId)}/chat`, {
    method: "POST",
    body: JSON.stringify({ message, history }),
  });
}

export function decideLink(
  dossierId: string,
  linkId: string,
  decision: "accepted" | "rejected",
  rationale: string,
): Promise<LinkDecisionResult> {
  return request<LinkDecisionResult>(
    `/dossiers/${encodeURIComponent(dossierId)}/links/${encodeURIComponent(linkId)}/decision`,
    {
      method: "POST",
      body: JSON.stringify({ decision, rationale }),
    },
  );
}

// ---- flood alerts ----------------------------------------------------------
export function listFloodAlerts(): Promise<FloodAlert[]> {
  return request<FloodAlert[]>("/analyst/flood-alerts");
}

// ---- OSINT -----------------------------------------------------------------
export function osintSearch(query: string, limit = 10): Promise<OsintResult> {
  return request<OsintResult>("/analyst/osint/search", {
    method: "POST",
    body: JSON.stringify({ query, limit }),
  });
}

// ---- evidence --------------------------------------------------------------
export function reviewObservation(
  dossierId: string,
  observationId: string,
  status: "analyst_reviewed" | "analyst_corrected" | "rejected",
  payload: { note?: string; corrected_text?: string } = {},
): Promise<Observation> {
  return request<Observation>(
    `/dossiers/${encodeURIComponent(dossierId)}/observations/${encodeURIComponent(observationId)}/review`,
    {
      method: "POST",
      body: JSON.stringify({ status, ...payload }),
    },
  );
}

export function evidenceContentUrl(evidenceId: string): string {
  return `${API}/evidence/${encodeURIComponent(evidenceId)}/content`;
}

// ---- evidence laboratory ---------------------------------------------------
export function getLaboratory(dossierId: string): Promise<Laboratory> {
  return request<Laboratory>(`/dossiers/${encodeURIComponent(dossierId)}/laboratory`);
}

export function evidenceDerivativeUrl(evidenceId: string, name: string): string {
  return `${API}/evidence/${encodeURIComponent(evidenceId)}/derivative/${encodeURIComponent(name)}`;
}

/** The storage key ends with the file name; the derivative endpoint needs only that. */
export function derivativeName(key: string): string {
  const parts = key.split("/");
  return parts[parts.length - 1] ?? key;
}

// ---- relationship explorer (Phase 4 §17) -----------------------------------
export interface GraphNode {
  id: string;
  kind: "dossier" | "report" | "evidence" | "claim" | "entity" | string;
  label: string;
  subtitle: string | null;
  status: string | null;
  meta: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  kind: string;
  label: string;
  status: string | null;
  machine_proposed: boolean;
  human_confirmed: boolean;
  explanation: string | null;
  meta: Record<string, unknown>;
}

export interface DossierGraph {
  dossier_id: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  counts: Record<string, number>;
  notices: string[];
}

export function getDossierGraph(dossierId: string): Promise<DossierGraph> {
  return request<DossierGraph>(`/dossiers/${encodeURIComponent(dossierId)}/graph`);
}

// ---- dossier workspace (Phase 4 §18) ---------------------------------------
export interface TimelineEntry {
  submission_id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  category_label: string | null;
  location: string | null;
  status: string;
  event_reported_at: string | null;
  source_published_at: string | null;
  submitted_at: string | null;
  processed_at: string | null;
}

export interface WorkspaceNote {
  id: string;
  author_id: string | null;
  author_name: string | null;
  body: string;
  created_at: string;
}

export interface WorkspaceDecision {
  id: string;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  target_type: string;
  target_id: string;
  rationale: string;
  prior_state: Record<string, unknown> | null;
  new_state: Record<string, unknown> | null;
  created_at: string;
}

export interface WorkspaceActivity {
  seq: number;
  occurred_at: string;
  actor_service: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
}

export interface ProvenanceLink {
  kind: string;
  id: string;
  label: string;
  reference_code: string | null;
}

export interface DossierWorkspace {
  dossier_id: string;
  timeline: TimelineEntry[];
  notes: WorkspaceNote[];
  decisions: WorkspaceDecision[];
  activity: WorkspaceActivity[];
  provenance: ProvenanceLink[];
  counts: Record<string, number>;
}

export function getDossierWorkspace(dossierId: string): Promise<DossierWorkspace> {
  return request<DossierWorkspace>(`/dossiers/${encodeURIComponent(dossierId)}/workspace`);
}

export function addDossierNote(dossierId: string, body: string): Promise<WorkspaceNote> {
  return request<WorkspaceNote>(`/dossiers/${encodeURIComponent(dossierId)}/notes`, {
    method: "POST",
    body: JSON.stringify({ body }),
  });
}

// ---- PDF briefing export (Phase 4 §19) -------------------------------------
/** Fetch the server-rendered ICD 203 PDF with the analyst cookie and save it. */
export async function downloadDossierPdf(dossierId: string): Promise<void> {
  const response = await fetch(`${API}/dossiers/${encodeURIComponent(dossierId)}/export.pdf`, {
    credentials: "include",
  });
  if (!response.ok) {
    throw new Error(`PDF export failed with status ${response.status}.`);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `icd203-${dossierId.slice(0, 8)}.pdf`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

// ---- administration --------------------------------------------------------
// The officer role that unlocks the administrator console. Kept in step with
// the backend's ``admin_role`` setting (app/core/config.py).
export const ADMIN_ROLE = "administrator";

export interface Account {
  id: string;
  username: string;
  display_name: string;
  role: string;
  jurisdiction: string | null;
  clearance: number;
  is_active: boolean;
  created_at: string;
}

export interface AccountList {
  items: Account[];
  total: number;
}

export interface AccountCreate {
  username: string;
  display_name: string;
  password: string;
  role: string;
  clearance: number;
  jurisdiction: string | null;
}

export interface AccountUpdate {
  display_name?: string;
  role?: string;
  clearance?: number;
  jurisdiction?: string | null;
  is_active?: boolean;
  password?: string;
}

export interface AuditEventRow {
  seq: number;
  occurred_at: string;
  actor_id: string | null;
  actor_service: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  purpose: string | null;
  details: Record<string, unknown>;
}

export interface AuditList {
  items: AuditEventRow[];
  total: number;
  limit: number;
  offset: number;
  access_recorded: boolean;
}

export interface AuditVerify {
  intact: boolean;
  events_checked: number;
  first_bad_seq: number | null;
  verified_at: string;
}

export interface SystemConfig {
  llm_provider: string;
  llm_enabled: boolean;
  embedding_dim: number;
  link_candidate_threshold: number;
  link_machine_threshold: number;
  correlation_time_window_hours: number;
  flood_window_minutes: number;
  flood_burst_count: number;
  osint_enabled: boolean;
  evidence_max_bytes: number;
  evidence_max_files: number;
  analyst_session_hours: number;
  cookie_secure: boolean;
  admin_role: string;
}

export function getAdminMe(): Promise<Account> {
  return request<Account>("/admin/me");
}

export function listAccounts(): Promise<AccountList> {
  return request<AccountList>("/admin/accounts");
}

export function createAccount(body: AccountCreate): Promise<Account> {
  return request<Account>("/admin/accounts", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateAccount(accountId: string, body: AccountUpdate): Promise<Account> {
  return request<Account>(`/admin/accounts/${encodeURIComponent(accountId)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function listAudit(params: { action?: string; limit?: number; offset?: number } = {}): Promise<AuditList> {
  const query = new URLSearchParams();
  if (params.action) query.set("action", params.action);
  if (params.limit) query.set("limit", String(params.limit));
  if (params.offset) query.set("offset", String(params.offset));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return request<AuditList>(`/admin/audit${suffix}`);
}

export function verifyAudit(): Promise<AuditVerify> {
  return request<AuditVerify>("/admin/audit/verify", { method: "POST" });
}

export function getSystemConfig(): Promise<SystemConfig> {
  return request<SystemConfig>("/admin/config");
}

// ---- helpers ---------------------------------------------------------------
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
