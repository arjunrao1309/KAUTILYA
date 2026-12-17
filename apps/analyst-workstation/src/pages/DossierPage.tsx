import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock,
  Download,
  Eye,
  FileText,
  Layers,
  Loader2,
  MapPin,
  Network,
  Quote,
  Send,
  ShieldAlert,
  Sparkles,
  Users,
  X,
  XCircle,
} from "lucide-react";
import {
  decideLink,
  downloadDossierPdf,
  evidenceContentUrl,
  formatBytes,
  formatDateTime,
  generateDebrief,
  getDossier,
  getDossierGraph,
  getDossierWorkspace,
  getLaboratory,
  sendChat,
  type AiTrace,
  type ChatSource,
  type CorroborationRow,
  type DebriefResult,
  type DossierDetail,
  type DossierGraph,
  type DossierWorkspace as WorkspaceData,
  type GraphNode,
  type Laboratory,
  type SourceRating,
} from "@/lib/api";
import { EmptyState, KindIcon, Label, Panel, StatusPill } from "@/components/ui";
import { AiTraceBadge, CitationChips } from "@/components/AiBadges";
import DossierMap from "@/components/DossierMap";
import DossierWorkspace from "@/components/DossierWorkspace";
import EvidenceLaboratory from "@/components/EvidenceLaboratory";
import RelationshipGraph from "@/components/RelationshipGraph";

type Tab = "overview" | "evidence" | "analysis" | "workspace";

const TABS: { key: Tab; label: string; icon: typeof Layers }[] = [
  { key: "overview", label: "Brief", icon: FileText },
  { key: "evidence", label: "Evidence", icon: Layers },
  { key: "analysis", label: "Analysis", icon: Network },
  { key: "workspace", label: "Timeline & notes", icon: Clock },
];

function signalLabel(key: string): string {
  return key.replace(/_/g, " ");
}

function formatSignalValue(value: unknown): string {
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(2);
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (value === null || value === undefined) return "—";
  return String(value);
}

// ---- Admiralty (NATO) source / information grading -------------------------
function AdmiraltyBadge({ rating }: { rating?: SourceRating }) {
  if (!rating) return <span className="font-mono text-[11px] text-ink-600">—</span>;
  return (
    <span
      title={`${rating.source_label} source / ${rating.information_label} information${
        rating.source_basis ? ` — ${rating.source_basis}` : ""
      }`}
      className="cursor-help border border-saffron-600/50 bg-ink-950 px-2 py-0.5 font-mono text-[10px] font-semibold tracking-[0.1em] text-saffron-300"
    >
      {rating.code}
    </span>
  );
}

// ---- Corroboration row -----------------------------------------------------
function CorroborationRowView({
  row,
  dossierId,
  onDecided,
}: {
  row: CorroborationRow;
  dossierId: string;
  onDecided: () => void;
}) {
  const [pending, setPending] = useState<"accepted" | "rejected" | null>(null);
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recorded, setRecorded] = useState<string | null>(null);

  const signals = Object.entries(row.signals ?? {});

  async function submit(decision: "accepted" | "rejected") {
    if (rationale.trim().length < 3) {
      setError("Rationale must be at least 3 characters.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await decideLink(dossierId, row.link_id, decision, rationale.trim());
      setRecorded(
        `Decision recorded: ${result.status}${result.decided_by ? ` by ${result.decided_by}` : ""}.`,
      );
      setPending(null);
      setRationale("");
      onDecided();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not record decision.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="px-5 py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2 font-mono text-xs text-ink-200">
          <span className="text-saffron-300">{row.a_reference ?? row.a.slice(0, 8)}</span>
          <span className="text-ink-600">↔</span>
          <span className="text-saffron-300">{row.b_reference ?? row.b.slice(0, 8)}</span>
        </div>
        <div className="flex items-center gap-3">
          <span className="font-mono text-sm font-semibold text-saffron-400">
            {Math.round((row.score ?? 0) * 100)}%
          </span>
          <StatusPill status={row.status} />
        </div>
      </div>

      {signals.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1">
          {signals.map(([key, value]) => (
            <span key={key} className="font-mono text-[10px] uppercase tracking-[0.1em] text-ink-500">
              {signalLabel(key)}: <span className="text-ink-300">{formatSignalValue(value)}</span>
            </span>
          ))}
        </div>
      )}

      {recorded ? (
        <div className="mt-3 flex items-center gap-2 border border-green-500/40 bg-green-500/10 px-3 py-2">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-green-400" />
          <p className="font-mono text-[11px] text-green-300">{recorded}</p>
        </div>
      ) : pending ? (
        <div className="mt-3">
          <textarea
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            rows={2}
            placeholder="Rationale for this decision (min 3 characters)…"
            className="w-full border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-xs text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
          />
          {error && <p className="mt-1.5 font-mono text-[11px] text-red-400">{error}</p>}
          <div className="mt-2 flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => submit(pending)}
              className={`flex items-center gap-1.5 border px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] transition disabled:opacity-60 ${
                pending === "accepted"
                  ? "border-green-500/60 text-green-400 hover:bg-green-500/10"
                  : "border-red-500/60 text-red-400 hover:bg-red-500/10"
              }`}
            >
              {busy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              Confirm {pending}
            </button>
            <button
              type="button"
              onClick={() => {
                setPending(null);
                setError(null);
              }}
              className="border border-ink-700 px-3 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-300 transition hover:border-ink-500"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-3 flex items-center gap-2">
          <button
            type="button"
            onClick={() => setPending("accepted")}
            className="flex items-center gap-1.5 border border-green-500/60 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-green-400 transition hover:bg-green-500/10"
          >
            <Check className="h-3.5 w-3.5" />
            Accept
          </button>
          <button
            type="button"
            onClick={() => setPending("rejected")}
            className="flex items-center gap-1.5 border border-red-500/60 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-red-400 transition hover:bg-red-500/10"
          >
            <X className="h-3.5 w-3.5" />
            Reject
          </button>
        </div>
      )}
    </li>
  );
}

// ---- Chat ------------------------------------------------------------------
interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  sources?: ChatSource[];
  generated_by?: string;
  trace?: AiTrace | null;
  citation_tokens?: string[];
}

function CorridorChat({ dossierId }: { dossierId: string }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const message = input.trim();
    if (!message || busy) return;

    const history = messages.map((m) => ({ role: m.role, content: m.content }));
    setMessages((prev) => [...prev, { role: "user", content: message }]);
    setInput("");
    setBusy(true);
    setError(null);
    try {
      const result = await sendChat(dossierId, message, history);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: result.reply,
          sources: result.sources ?? [],
          generated_by: result.generated_by,
          trace: result.trace ?? null,
          citation_tokens: result.citation_tokens ?? [],
        },
      ]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Corridor chat failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col">
      <div ref={scrollRef} className="max-h-96 min-h-[8rem] space-y-4 overflow-y-auto px-5 py-4">
        {messages.length === 0 && (
          <p className="text-sm text-ink-500">
            Ask a question about this dossier. Answers carry citation tokens back to the exact
            report, timestamp or document page.
          </p>
        )}
        {messages.map((m, index) => (
          <div key={index}>
            {m.role === "user" ? (
              <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-ink-500">Officer</p>
            ) : (
              <AiTraceBadge trace={m.trace} generatedBy={m.generated_by} />
            )}
            <p
              className={`mt-1.5 whitespace-pre-wrap text-sm leading-relaxed ${
                m.role === "user" ? "text-ink-200" : "text-ink-100"
              }`}
            >
              {m.content}
            </p>
            {m.sources && m.sources.length > 0 && (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {m.sources.map((s, i) => (
                  <span
                    key={i}
                    title={s.snippet}
                    className="cursor-help border border-ink-700 bg-ink-950 px-2 py-1 font-mono text-[10px] text-ink-400"
                  >
                    {s.citation ? `[${s.citation}]` : `[${s.ref}]`}{" "}
                    {s.timestamp_start != null
                      ? `@ ${Math.floor(s.timestamp_start / 60)
                          .toString()
                          .padStart(2, "0")}:${Math.floor(s.timestamp_start % 60)
                          .toString()
                          .padStart(2, "0")}`
                      : s.page_number != null
                        ? `p.${s.page_number}`
                        : ""}{" "}
                    {s.title}
                  </span>
                ))}
              </div>
            )}
            <CitationChips tokens={m.citation_tokens} />
          </div>
        ))}
        {busy && (
          <div className="flex items-center gap-2 text-ink-500">
            <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
            <span className="font-mono text-[10px] uppercase tracking-[0.16em]">
              Consulting the dossier…
            </span>
          </div>
        )}
      </div>

      {error && (
        <p className="border-t border-ink-800 px-5 py-2 font-mono text-[11px] text-red-400">{error}</p>
      )}

      <form onSubmit={handleSubmit} className="flex items-center gap-2 border-t border-ink-800 p-3">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a question about this dossier…"
          className="flex-1 border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
        />
        <button
          type="submit"
          disabled={busy || !input.trim()}
          className="flex items-center gap-1.5 bg-saffron-400 px-4 py-2 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
        >
          <Send className="h-4 w-4" />
          Send
        </button>
      </form>
    </div>
  );
}

// ---- Page ------------------------------------------------------------------
export default function DossierPage() {
  const { dossierId = "" } = useParams();
  const [tab, setTab] = useState<Tab>("overview");
  const [dossier, setDossier] = useState<DossierDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [focus, setFocus] = useState("");
  const [debrief, setDebrief] = useState<DebriefResult | null>(null);
  const [debriefBusy, setDebriefBusy] = useState(false);
  const [debriefError, setDebriefError] = useState<string | null>(null);

  const [laboratory, setLaboratory] = useState<Laboratory | null>(null);
  const [labError, setLabError] = useState<string | null>(null);

  const [graph, setGraph] = useState<DossierGraph | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);

  const [workspace, setWorkspace] = useState<WorkspaceData | null>(null);
  const [workspaceError, setWorkspaceError] = useState<string | null>(null);

  const [pdfBusy, setPdfBusy] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDossier(await getDossier(dossierId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load dossier.");
    }
  }, [dossierId]);

  const loadLaboratory = useCallback(async () => {
    try {
      setLaboratory(await getLaboratory(dossierId));
      setLabError(null);
    } catch (err) {
      setLabError(err instanceof Error ? err.message : "Failed to load laboratory.");
    }
  }, [dossierId]);

  const loadWorkspace = useCallback(async () => {
    try {
      setWorkspace(await getDossierWorkspace(dossierId));
      setWorkspaceError(null);
    } catch (err) {
      setWorkspaceError(err instanceof Error ? err.message : "Failed to load workspace.");
    }
  }, [dossierId]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setTab("overview");
    setDebrief(null);
    getDossier(dossierId)
      .then((data) => {
        if (active) setDossier(data);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load dossier.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [dossierId]);

  // Secondary reads: a failure in one must not take the dossier page down.
  useEffect(() => {
    let active = true;
    setLaboratory(null);
    setLabError(null);
    getLaboratory(dossierId)
      .then((data) => {
        if (active) setLaboratory(data);
      })
      .catch((err: unknown) => {
        if (active) setLabError(err instanceof Error ? err.message : "Failed to load laboratory.");
      });
    return () => {
      active = false;
    };
  }, [dossierId]);

  useEffect(() => {
    let active = true;
    setGraph(null);
    setGraphError(null);
    getDossierGraph(dossierId)
      .then((data) => {
        if (active) setGraph(data);
      })
      .catch((err: unknown) => {
        if (active) setGraphError(err instanceof Error ? err.message : "Failed to load graph.");
      });
    return () => {
      active = false;
    };
  }, [dossierId]);

  useEffect(() => {
    let active = true;
    setWorkspace(null);
    setWorkspaceError(null);
    getDossierWorkspace(dossierId)
      .then((data) => {
        if (active) setWorkspace(data);
      })
      .catch((err: unknown) => {
        if (active) setWorkspaceError(err instanceof Error ? err.message : "Failed to load workspace.");
      });
    return () => {
      active = false;
    };
  }, [dossierId]);

  async function handlePdfExport() {
    setPdfBusy(true);
    setPdfError(null);
    try {
      await downloadDossierPdf(dossierId);
    } catch (err) {
      setPdfError(err instanceof Error ? err.message : "PDF export failed.");
    } finally {
      setPdfBusy(false);
    }
  }

  function handleGraphNode(node: GraphNode) {
    if (node.kind === "evidence") {
      setTab("evidence");
      return;
    }
    if (node.kind === "report") {
      setTab("overview");
      window.setTimeout(
        () => document.getElementById("linked-reports")?.scrollIntoView({ behavior: "smooth", block: "start" }),
        50,
      );
    }
  }

  async function handleDebrief() {
    setDebriefBusy(true);
    setDebriefError(null);
    try {
      setDebrief(await generateDebrief(dossierId, focus.trim() || null));
    } catch (err) {
      setDebriefError(err instanceof Error ? err.message : "Debrief generation failed.");
    } finally {
      setDebriefBusy(false);
    }
  }

  if (loading) {
    return (
      <div className="flex items-center gap-3 py-20 text-ink-400">
        <Loader2 className="h-5 w-5 animate-spin text-saffron-400" />
        <span className="font-mono text-xs uppercase tracking-[0.16em]">Opening dossier…</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-4">
        <Link
          to="/dossiers"
          className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-ink-400 hover:text-ink-100"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to dossiers
        </Link>
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      </div>
    );
  }

  if (!dossier) {
    return <EmptyState message="This dossier could not be found." />;
  }

  const content = dossier.content ?? {};
  const floodAlerts = dossier.flood_alerts ?? [];
  const submissions = dossier.submissions ?? [];
  const evidenceItems = dossier.evidence ?? [];
  const corroboration = content.corroboration ?? [];
  const openQuestions = content.open_questions ?? [];
  const entities = content.entities ?? [];
  const sourceRatings = content.source_ratings ?? [];
  const ratingBySubmission = new Map(sourceRatings.map((rating) => [rating.submission_id, rating]));
  const mapPoints = content.map_points ?? [];
  const timeline = [...(content.timeline ?? [])].sort((a, b) => {
    const ta = a.incident_at ? new Date(a.incident_at).getTime() : Infinity;
    const tb = b.incident_at ? new Date(b.incident_at).getTime() : Infinity;
    return ta - tb;
  });
  const awaitingReview = laboratory?.counts?.awaiting_review ?? 0;

  return (
    <div className="space-y-5">
      <Link
        to="/dossiers"
        className="inline-flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-ink-400 hover:text-ink-100"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to dossiers
      </Link>

      {floodAlerts.length > 0 && (
        <div className="border border-saffron-600/50 bg-saffron-500/10 p-4">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-5 w-5 text-saffron-300" />
            <h2 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-saffron-200">
              Information-flooding warning
            </h2>
          </div>
          <ul className="mt-3 space-y-2">
            {floodAlerts.map((alert) => (
              <li key={alert.id} className="text-sm text-ink-200">
                <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-saffron-300">
                  {alert.location ?? "unknown"} · {alert.count} reports · {formatDateTime(alert.created_at)}
                </span>
                <p className="mt-1 leading-relaxed text-ink-300">{alert.assessment}</p>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Header */}
      <header className="border border-ink-800 bg-ink-900 p-5">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="font-display text-2xl font-bold text-ink-50">{dossier.title}</h1>
          <StatusPill status={dossier.status} />
          <span className="rounded-full border border-ink-700 px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-400">
            v{dossier.version}
          </span>
          <span className="rounded-full border border-saffron-600/50 px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.14em] text-saffron-300">
            {dossier.classification}
          </span>
        </div>
        {dossier.summary && (
          <p className="mt-3 max-w-3xl text-sm leading-relaxed text-ink-300">{dossier.summary}</p>
        )}
        <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1.5">
          <Label>Scope: {dossier.scope ?? "—"}</Label>
          <span className="text-ink-700">·</span>
          <Label>{dossier.submission_count} reports</Label>
          <span className="text-ink-700">·</span>
          <Label>{dossier.evidence_count} evidence</Label>
          <span className="text-ink-700">·</span>
          <Label>Updated {formatDateTime(dossier.updated_at)}</Label>
          {laboratory && awaitingReview > 0 && (
            <>
              <span className="text-ink-700">·</span>
              <Label className="text-sky-300">{awaitingReview} observations awaiting review</Label>
            </>
          )}
          <button
            type="button"
            onClick={handlePdfExport}
            disabled={pdfBusy}
            title="Download the ICD 203 briefing as a server-rendered PDF"
            className="ml-auto flex items-center gap-1.5 border border-ink-700 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300 disabled:opacity-60"
          >
            {pdfBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
            Export ICD 203 · PDF
          </button>
        </div>
        {pdfError && <p className="mt-2 font-mono text-[11px] text-red-400">{pdfError}</p>}
      </header>

      {/* Workflow tabs */}
      <div className="flex flex-wrap gap-1 border-b border-ink-800">
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={`flex items-center gap-2 border-b-2 px-4 py-2.5 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] transition ${
                active
                  ? "border-saffron-400 text-saffron-200"
                  : "border-transparent text-ink-500 hover:text-ink-200"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {item.label}
            </button>
          );
        })}
      </div>

      {tab === "overview" && (
        <div className="space-y-6">
          {/* AI debrief */}
          <Panel title="AI debrief (ICD 203)" bodyClassName="p-5">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
              <input
                type="text"
                value={focus}
                onChange={(e) => setFocus(e.target.value)}
                placeholder="Optional focus — e.g. actor links, timing, jurisdiction risk…"
                className="flex-1 border border-ink-700 bg-ink-950 px-3 py-2.5 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={handleDebrief}
                disabled={debriefBusy}
                className="flex items-center justify-center gap-2 bg-saffron-400 px-5 py-2.5 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
              >
                {debriefBusy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="h-4 w-4" />
                )}
                {debriefBusy ? "Generating…" : "Generate debrief"}
              </button>
            </div>

            {debriefError && <p className="mt-3 font-mono text-[11px] text-red-400">{debriefError}</p>}

            {debrief && (
              <div className="mt-4 border-t border-ink-800 pt-4">
                <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
                  <AiTraceBadge trace={debrief.trace} generatedBy={debrief.generated_by} />
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                    <span>{debrief.model}</span>
                    <span className="text-ink-700">·</span>
                    <span>{debrief.retrieved ?? 0} passages retrieved</span>
                    <span className="text-ink-700">·</span>
                    <span>{formatDateTime(debrief.generated_at)}</span>
                  </div>
                </div>
                <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
                  {debrief.narrative}
                </p>
                <CitationChips tokens={debrief.citation_tokens} />
              </div>
            )}

            {!debrief && !debriefBusy && !debriefError && (
              <p className="mt-3 flex items-center gap-2 text-sm text-ink-500">
                <Quote className="h-4 w-4" />
                Generate a six-section ICD 203 debrief from the dossier's reports and evidence.
              </p>
            )}
          </Panel>

          {/* Corridor chat */}
          <Panel title="Ask the dossier" bodyClassName="p-0">
            <CorridorChat dossierId={dossierId} />
          </Panel>

          {/* Linked reports */}
          <Panel id="linked-reports" title="Linked reports" bodyClassName="p-0">
            {submissions.length === 0 ? (
              <div className="p-5">
                <EmptyState message="No citizen reports are linked to this dossier." />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[54rem] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-ink-800">
                      {["Reference", "Title", "Category", "Location", "Incident time", "Evidence", "Admiralty", "Status"].map(
                        (h) => (
                          <th
                            key={h}
                            className="px-5 py-2.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-500"
                          >
                            {h}
                          </th>
                        ),
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {submissions.map((s) => (
                      <tr key={s.id} className="border-b border-ink-800 last:border-b-0">
                        <td className="px-5 py-3 font-mono text-xs text-saffron-300">
                          {s.reference_code ?? "—"}
                        </td>
                        <td className="px-5 py-3 text-sm text-ink-100">{s.title ?? "Untitled"}</td>
                        <td className="px-5 py-3 font-mono text-[11px] text-ink-400">
                          {s.category_label ?? s.category ?? "—"}
                        </td>
                        <td className="px-5 py-3 font-mono text-[11px] text-ink-400">
                          {s.incident_location ?? "—"}
                        </td>
                        <td className="px-5 py-3 font-mono text-[11px] text-ink-400">
                          {formatDateTime(s.incident_at)}
                        </td>
                        <td className="px-5 py-3 font-mono text-[11px] text-ink-400">
                          {s.evidence_count}
                        </td>
                        <td className="px-5 py-3">
                          <AdmiraltyBadge rating={ratingBySubmission.get(s.id)} />
                        </td>
                        <td className="px-5 py-3">
                          <StatusPill status={s.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
      )}

      {tab === "evidence" && (
        <div className="space-y-6">
          {labError ? (
            <Panel title="Evidence laboratory" bodyClassName="p-5">
              <p className="font-mono text-[11px] text-red-400">{labError}</p>
            </Panel>
          ) : laboratory ? (
            <EvidenceLaboratory
              dossier={dossier}
              debrief={debrief}
              laboratory={laboratory}
              onReviewed={() => void loadLaboratory()}
            />
          ) : (
            <Panel title="Evidence laboratory" bodyClassName="p-5">
              <div className="flex items-center gap-3 text-ink-400">
                <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
                <span className="font-mono text-[11px] uppercase tracking-[0.14em]">
                  Loading extracted observations…
                </span>
              </div>
            </Panel>
          )}

          <Panel title="Original evidence files" bodyClassName="p-0">
            {evidenceItems.length === 0 ? (
              <div className="p-5">
                <EmptyState message="No evidence artefacts are attached to this dossier." />
              </div>
            ) : (
              <ul className="divide-y divide-ink-800">
                {evidenceItems.map((item) => (
                  <li key={item.id} className="flex items-start gap-3 px-5 py-4">
                    <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center border border-ink-700 bg-ink-950 text-ink-400">
                      <KindIcon kind={item.kind} className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <span className="truncate text-sm font-medium text-ink-100">
                          {item.original_filename ?? "Untitled artefact"}
                        </span>
                        <Label>{item.kind}</Label>
                        {item.submission_reference && (
                          <Label className="text-saffron-400">{item.submission_reference}</Label>
                        )}
                      </div>
                      <p className="mt-1 font-mono text-[11px] text-ink-500">
                        {item.media_type} · {formatBytes(item.size_bytes)} · original preserved
                      </p>
                      {item.caption && (
                        <p className="mt-1.5 border-l-2 border-saffron-400 pl-3 text-xs leading-relaxed text-ink-400">
                          {item.caption}
                        </p>
                      )}
                    </div>
                    <a
                      href={evidenceContentUrl(item.id)}
                      target="_blank"
                      rel="noreferrer"
                      className="flex shrink-0 items-center gap-1.5 border border-ink-700 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      Open
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}

      {tab === "analysis" && (
        <div className="space-y-6">
          {/* Corroboration / the grinder */}
          <Panel
            title="Corroboration proposals"
            actions={
              <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                <Network className="h-3.5 w-3.5" />
                {corroboration.length} proposals
              </span>
            }
            bodyClassName="p-0"
          >
            {corroboration.length === 0 ? (
              <div className="p-5">
                <EmptyState message="No correlation proposals are awaiting a decision." />
              </div>
            ) : (
              <ul className="divide-y divide-ink-800">
                {corroboration.map((row) => (
                  <CorroborationRowView
                    key={row.link_id}
                    row={row}
                    dossierId={dossierId}
                    onDecided={() => {
                      void load();
                      void loadLaboratory();
                    }}
                  />
                ))}
              </ul>
            )}
          </Panel>

          <div className="grid gap-6 lg:grid-cols-2">
            {/* Contradictions */}
            <Panel title="Contradictions & open questions" bodyClassName="p-5">
              {openQuestions.length === 0 ? (
                <p className="text-sm text-ink-500">None flagged.</p>
              ) : (
                <ul className="space-y-2.5">
                  {openQuestions.map((q, index) => (
                    <li key={index} className="flex items-start gap-2.5">
                      <span className="mt-1 h-1.5 w-1.5 shrink-0 bg-saffron-400" />
                      <p className="text-sm leading-relaxed text-ink-300">{q}</p>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>

            {/* Entities */}
            <Panel
              title="Entities"
              actions={
                <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                  <Users className="h-3.5 w-3.5" />
                  {entities.length}
                </span>
              }
              bodyClassName="p-0"
            >
              {entities.length === 0 ? (
                <div className="p-5">
                  <EmptyState message="No entities have been extracted from this dossier." />
                </div>
              ) : (
                <ul className="divide-y divide-ink-800">
                  {entities.map((e, index) => (
                    <li
                      key={e.entity_id ?? index}
                      className="flex items-center justify-between gap-3 px-5 py-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm text-ink-100">{e.label}</p>
                        <Label className="text-saffron-400">{e.type}</Label>
                      </div>
                      <span className="shrink-0 font-mono text-xs text-ink-400">
                        {e.mentions} mentions
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>

          {/* Relationship explorer */}
          {graphError ? (
            <Panel title="Relationship explorer" bodyClassName="p-5">
              <p className="font-mono text-[11px] text-red-400">{graphError}</p>
            </Panel>
          ) : graph ? (
            <RelationshipGraph graph={graph} onNodeClick={handleGraphNode} />
          ) : (
            <Panel title="Relationship explorer" bodyClassName="p-5">
              <div className="flex items-center gap-3 text-ink-400">
                <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
                <span className="font-mono text-[11px] uppercase tracking-[0.14em]">
                  Mapping dossier relationships…
                </span>
              </div>
            </Panel>
          )}

          {/* Map */}
          <Panel
            title="Geospatial plot"
            actions={
              <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                <MapPin className="h-3.5 w-3.5" />
                {mapPoints.length} of {submissions.length} located
              </span>
            }
            bodyClassName="p-0"
          >
            <DossierMap points={mapPoints} centre={content.map_centre ?? null} />
          </Panel>
        </div>
      )}

      {tab === "workspace" && (
        <div className="space-y-6">
          {/* Timeline */}
          <Panel title="Incident timeline" bodyClassName="p-0">
            {timeline.length === 0 ? (
              <div className="p-5">
                <EmptyState icon={Clock} message="No timeline events are available." />
              </div>
            ) : (
              <ul className="divide-y divide-ink-800">
                {timeline.map((event, index) => (
                  <li key={event.submission_id ?? index} className="flex items-start gap-4 px-5 py-3.5">
                    <span className="mt-0.5 flex shrink-0 items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                      <Clock className="h-3.5 w-3.5" />
                      {formatDateTime(event.incident_at)}
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm text-ink-100">{event.title ?? "Untitled report"}</p>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
                        {event.reference_code && (
                          <Label className="text-saffron-400">{event.reference_code}</Label>
                        )}
                        {event.category && <Label>{event.category}</Label>}
                        {event.location && <Label>{event.location}</Label>}
                        <AdmiraltyBadge rating={ratingBySubmission.get(event.submission_id)} />
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          {/* Dossier workspace */}
          {workspaceError ? (
            <Panel title="Dossier workspace" bodyClassName="p-5">
              <p className="font-mono text-[11px] text-red-400">{workspaceError}</p>
            </Panel>
          ) : workspace ? (
            <DossierWorkspace workspace={workspace} onNoteAdded={() => void loadWorkspace()} />
          ) : (
            <Panel title="Dossier workspace" bodyClassName="p-5">
              <div className="flex items-center gap-3 text-ink-400">
                <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
                <span className="font-mono text-[11px] uppercase tracking-[0.14em]">
                  Assembling workspace…
                </span>
              </div>
            </Panel>
          )}

          {content.signature && (
            <details className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-600">
              <summary className="flex cursor-pointer items-center gap-2 hover:text-ink-400">
                <XCircle className="h-3.5 w-3.5 rotate-45 text-ink-700" />
                Corpus integrity signature
              </summary>
              <p className="mt-1 break-all">{content.signature}</p>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
