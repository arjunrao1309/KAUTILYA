export interface Citizen {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  status: string;
  created_at: string;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  phone?: string;
  password: string;
  accept_terms: boolean;
}

export interface Category {
  value: string;
  label: string;
}

export interface ReportMeta {
  categories: Category[];
  max_files: number;
  max_file_bytes: number;
  accepted_kinds: string[];
  llm_enabled: boolean;
}

export interface EvidenceOut {
  id: string;
  kind: string;
  media_type: string;
  original_filename: string | null;
  size_bytes: number;
  sha256_prefix: string;
  caption: string | null;
}

export interface ReportSummary {
  id: string;
  reference_code: string | null;
  title: string | null;
  category: string | null;
  status: string;
  incident_at: string | null;
  incident_location: string | null;
  created_at: string;
  evidence_count: number;
  dossier_id: string | null;
}

export interface ReportDetail extends ReportSummary {
  description: string | null;
  evidence: EvidenceOut[];
  pipeline: Record<string, unknown> | null;
}

export interface ReportCreated {
  id: string;
  reference_code: string | null;
  status: string;
  title: string | null;
  category: string | null;
  incident_at: string | null;
  incident_location: string | null;
  created_at: string;
  evidence: EvidenceOut[];
  pipeline: Record<string, unknown> | null;
}

export interface ReportList {
  items: ReportSummary[];
  total: number;
}

export interface NewReportInput {
  title: string;
  category: string;
  description: string;
  incident_location: string;
  incident_at?: string;
  jurisdiction?: string;
  files: File[];
}

/** Anything the forms send: plain JSON, or multipart when evidence is attached. */
export type ReportInput = NewReportInput;

const API = "/api/v1";

function extractMessage(status: number, data: unknown, raw: string): string {
  const detail = (data as { detail?: unknown } | null)?.detail;

  if (typeof detail === "string") {
    return detail;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: { loc?: string[]; msg?: string }) => {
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
  const isForm = options.body instanceof FormData;

  let response: Response;
  try {
    response = await fetch(`${API}${endpoint}`, {
      ...options,
      credentials: "include",
      headers: {
        ...(isForm ? {} : { "Content-Type": "application/json" }),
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

// ---- authentication --------------------------------------------------------
export function registerCitizen(payload: RegisterPayload): Promise<Citizen> {
  return request<Citizen>("/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function loginCitizen(email: string, password: string): Promise<Citizen> {
  return request<Citizen>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function getCurrentCitizen(): Promise<Citizen> {
  return request<Citizen>("/auth/me");
}

export function logoutCitizen(): Promise<void> {
  return request<void>("/auth/logout", { method: "POST" });
}

// ---- verification ----------------------------------------------------------
export interface VerificationStatus {
  citizen_id: string;
  citizen_status: string;
  can_submit_reports: boolean;
}

export function getVerificationStatus(): Promise<VerificationStatus> {
  return request<VerificationStatus>("/verification/status");
}

// ---- reports ---------------------------------------------------------------
export function getReportMeta(): Promise<ReportMeta> {
  return request<ReportMeta>("/reports/meta");
}

export function createReport(input: NewReportInput): Promise<ReportCreated> {
  const form = new FormData();
  form.append("title", input.title);
  form.append("category", input.category);
  form.append("description", input.description);
  form.append("incident_location", input.incident_location);
  if (input.incident_at) {
    form.append("incident_at", input.incident_at);
  }
  if (input.jurisdiction) {
    form.append("jurisdiction", input.jurisdiction);
  }
  for (const file of input.files) {
    form.append("files", file, file.name);
  }

  return request<ReportCreated>("/reports", { method: "POST", body: form });
}

export function listReports(): Promise<ReportList> {
  return request<ReportList>("/reports");
}

export function getReport(referenceCode: string): Promise<ReportDetail> {
  return request<ReportDetail>(`/reports/${encodeURIComponent(referenceCode)}`);
}

export function evidenceUrl(referenceCode: string, evidenceId: string): string {
  return `${API}/reports/${encodeURIComponent(referenceCode)}/evidence/${evidenceId}/content`;
}

// ---- helpers ---------------------------------------------------------------
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function formatDateTime(value: string | null): string {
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
