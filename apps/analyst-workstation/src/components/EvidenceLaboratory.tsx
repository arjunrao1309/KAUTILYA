import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Check,
  Clock,
  Download,
  FileSearch,
  FileText,
  Image as ImageIcon,
  Link2,
  Loader2,
  Quote,
  Sparkles,
  Workflow,
  X,
} from "lucide-react";
import {
  derivativeName,
  evidenceContentUrl,
  evidenceDerivativeUrl,
  formatBytes,
  formatDateTime,
  reviewObservation,
  type DebriefResult,
  type DossierDetail,
  type Laboratory,
  type LabEvidence,
  type Observation,
} from "@/lib/api";
import { EmptyState, KindIcon, Label, Panel } from "@/components/ui";

// ---- helpers ---------------------------------------------------------------
function clock(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "--:--";
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

/** A stable, human-readable locator for an observation — the same shape used in
 *  RAG citations, so an analyst can reconcile a line in the lab to a citation. */
function locator(o: Observation): string {
  if (o.timestamp_start != null) return `@ ${clock(o.timestamp_start)}`;
  if (o.page_number != null) return `p.${o.page_number}`;
  return "";
}

function EngineTag({ observation }: { observation: Observation }) {
  const synthetic = observation.is_synthetic;
  const Icon = synthetic ? Workflow : Activity;
  return (
    <span
      title={
        synthetic
          ? "Deterministic synthetic placeholder — no extraction tool read this file. Never treated as evidence."
          : `Real extraction via ${observation.extraction_engine}${
              observation.processing_version ? ` (${observation.processing_version})` : ""
            }.`
      }
      className={`inline-flex items-center gap-1 border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] ${
        synthetic
          ? "border-ink-700 bg-ink-950 text-ink-400"
          : "border-green-500/50 bg-green-500/10 text-green-300"
      }`}
    >
      <Icon className="h-2.5 w-2.5" />
      {observation.extraction_engine}
    </span>
  );
}

const REVIEW_TONE: Record<string, string> = {
  machine_generated: "border-sky-500/50 bg-sky-500/10 text-sky-300",
  analyst_reviewed: "border-green-500/50 bg-green-500/10 text-green-300",
  analyst_corrected: "border-saffron-500/50 bg-saffron-500/10 text-saffron-300",
  rejected: "border-red-500/50 bg-red-500/10 text-red-300",
};

const REVIEW_LABEL: Record<string, string> = {
  machine_generated: "awaiting review",
  analyst_reviewed: "reviewed",
  analyst_corrected: "corrected",
  rejected: "rejected",
};

/** The three-way epistemic distinction: detection, interpretation, identification.
 *  Identification is never assigned automatically — it is a human decision. */
function EpistemicTag({ observation }: { observation: Observation }) {
  const cls = observation.epistemic_class ?? "detection";
  const tone =
    cls === "interpretation"
      ? "border-saffron-600/50 bg-saffron-500/10 text-saffron-300"
      : "border-ink-700 bg-ink-950 text-ink-300";
  const title =
    cls === "interpretation"
      ? "Machine interpretation — a descriptive caption that can be wrong; verify against the source frame."
      : cls === "identification"
        ? "Human identification recorded through analyst review."
        : "Detection — a measurable extraction (text, timestamp, frame or metadata) traced to the original file.";
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] ${tone}`}
    >
      {cls}
    </span>
  );
}

function ReviewStatusTag({ observation }: { observation: Observation }) {
  const status = observation.review_status || "machine_generated";
  return (
    <span
      title="Observations start awaiting analyst verification; only a named officer can mark one reviewed, corrected or rejected."
      className={`inline-flex items-center border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] ${
        REVIEW_TONE[status] ?? "border-ink-700 bg-ink-950 text-ink-400"
      }`}
    >
      {REVIEW_LABEL[status] ?? status.replace(/_/g, " ")}
    </span>
  );
}

function ReviewActions({
  observation,
  busy,
  onReview,
}: {
  observation: Observation;
  busy: boolean;
  onReview: (
    observation: Observation,
    status: "analyst_reviewed" | "analyst_corrected" | "rejected",
    correctedText?: string,
  ) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(observation.observation_text);

  if (observation.review_status && observation.review_status !== "machine_generated") {
    return null;
  }

  if (editing) {
    return (
      <div className="mt-2 border border-ink-800 bg-ink-950 p-2">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          rows={2}
          className="w-full border border-ink-700 bg-ink-900 px-2 py-1.5 font-mono text-xs text-ink-100 focus:border-saffron-500 focus:outline-none"
          placeholder="Corrected transcription or description (the original machine text is preserved)…"
        />
        <div className="mt-1.5 flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy || draft.trim().length === 0}
            onClick={() => onReview(observation, "analyst_corrected", draft.trim())}
            className="inline-flex items-center gap-1 border border-saffron-500/60 px-2 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] text-saffron-300 transition hover:bg-saffron-500/10 disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-2.5 w-2.5 animate-spin" /> : <Check className="h-2.5 w-2.5" />}
            Save correction
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setEditing(false);
              setDraft(observation.observation_text);
            }}
            className="border border-ink-700 px-2 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] text-ink-400 transition hover:border-ink-500"
          >
            Cancel
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
      <button
        type="button"
        disabled={busy}
        onClick={() => onReview(observation, "analyst_reviewed")}
        className="inline-flex items-center gap-1 border border-green-500/50 px-2 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] text-green-300 transition hover:bg-green-500/10 disabled:opacity-50"
        title="Mark this observation as verified against the original artefact"
      >
        {busy ? <Loader2 className="h-2.5 w-2.5 animate-spin" /> : <Check className="h-2.5 w-2.5" />}
        Verify
      </button>
      <button
        type="button"
        disabled={busy}
        onClick={() => setEditing(true)}
        className="inline-flex items-center gap-1 border border-saffron-500/50 px-2 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] text-saffron-300 transition hover:bg-saffron-500/10 disabled:opacity-50"
        title="Correct the machine text; the original reading is preserved in the audit record"
      >
        Correct
      </button>
      <button
        type="button"
        disabled={busy}
        onClick={() => onReview(observation, "rejected")}
        className="inline-flex items-center gap-1 border border-red-500/50 px-2 py-0.5 font-mono text-[9px] uppercase tracking-[0.12em] text-red-300 transition hover:bg-red-500/10 disabled:opacity-50"
        title="Reject this machine observation; the original file is preserved"
      >
        <X className="h-2.5 w-2.5" />
        Reject
      </button>
    </div>
  );
}

// ---- export ----------------------------------------------------------------
function download(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function buildMarkdown(
  dossier: DossierDetail,
  debrief: DebriefResult | null,
  lab: Laboratory,
  observations: Observation[] = lab.observations,
): string {
  const out: string[] = [];
  out.push("# ICD 203 — Analytic Dossier Briefing");
  out.push("");
  out.push(`- **Dossier:** ${dossier.title} (\`${dossier.id}\`)`);
  out.push(`- **Classification:** ${dossier.classification}`);
  out.push(`- **Status:** ${dossier.status} · v${dossier.version}`);
  out.push(`- **Prepared by:** KAUTILYA ATOIU — Analyst Workstation`);

  if (debrief) {
    const trace = debrief.trace;
    out.push(
      `- **Production:** ${
        debrief.generated_by === "offline"
          ? "deterministic rule engine (no model invoked)"
          : "live language model"
      }`,
    );
    if (trace) {
      out.push(
        `- **Model:** ${trace.provider} / ${trace.model_id} (prompt ${trace.prompt_version})${
          trace.is_fallback ? "" : ` · ${trace.latency_ms} ms`
        }`,
      );
    }
    out.push(`- **Debrief generated:** ${debrief.generated_at} · ${debrief.retrieved ?? 0} passages retrieved`);
  } else {
    out.push("- **Production:** no debrief generated at export time.");
  }
  out.push("");
  out.push("## Analytic narrative");
  out.push("");
  out.push(debrief ? debrief.narrative : "_No debrief has been generated for this dossier._");
  out.push("");

  if (debrief?.citation_tokens?.length) {
    out.push("## Citations");
    out.push("");
    for (const token of debrief.citation_tokens) out.push(`- \`${token}\``);
    out.push("");
  }

  out.push("## Appendix A — Machine-generated observations");
  out.push("");
  out.push("> Structured readings extracted from stored originals. Synthetic rows are deterministic");
  out.push("> placeholders produced when no extraction tool was present; they are never evidence.");
  out.push("");
  for (const o of observations) {
    const loc = locator(o);
    out.push(
      `- \`${o.reference_code ?? o.evidence_id.slice(0, 8)}\`${loc ? ` ${loc}` : ""} [${
        o.epistemic_class ?? "detection"
      }; ${o.extraction_engine}${o.is_synthetic ? ", synthetic" : ""}; ${
        o.review_status || "machine_generated"
      }] ${o.observation_text.replace(/\s+/g, " ").trim()}`,
    );
  }
  out.push("");

  out.push("## Appendix B — Extracted claims");
  out.push("");
  if (lab.claims.length === 0) {
    out.push("_No discrete claims were extracted._");
  } else {
    for (const c of lab.claims) {
      out.push(
        `- [${c.reference_code ?? c.submission_id.slice(0, 8)}] **${c.claim_type}** (${c.source_modality}${
          c.stated_certainty ? `, stated: ${c.stated_certainty}` : ""
        }): ${c.text.replace(/\s+/g, " ").trim()}`,
      );
    }
  }
  out.push("");

  out.push("## Appendix C — Source-dependency / provenance flags");
  out.push("");
  if (lab.source_dependencies.length === 0) {
    out.push("_No shared-source dependencies detected between linked reports._");
  } else {
    for (const d of lab.source_dependencies) {
      out.push(
        `- **${d.kind}** \`${d.value}\` — shared by ${d.references.join(", ")} (independence cannot be assumed).`,
      );
    }
  }
  out.push("");

  out.push("## Appendix D — Contradiction queue");
  out.push("");
  if (lab.contradictions.length === 0) {
    out.push("_No contradictions queued._");
  } else {
    for (const c of lab.contradictions) out.push(`- ${c}`);
  }
  out.push("");
  out.push(`_Exported ${new Date().toISOString()} from the KAUTILYA Evidence Laboratory._`);
  return out.join("\n");
}

function buildJson(
  dossier: DossierDetail,
  debrief: DebriefResult | null,
  lab: Laboratory,
  observations: Observation[] = lab.observations,
) {
  return JSON.stringify(
    {
      schema: "kautilya.icd203.v1",
      exported_at: new Date().toISOString(),
      dossier: {
        id: dossier.id,
        title: dossier.title,
        classification: dossier.classification,
        status: dossier.status,
        version: dossier.version,
        report_count: dossier.submission_count,
        evidence_count: dossier.evidence_count,
      },
      production: debrief
        ? {
            generated_by: debrief.generated_by,
            model: debrief.model,
            generated_at: debrief.generated_at,
            retrieved: debrief.retrieved ?? 0,
            trace: debrief.trace ?? null,
          }
        : null,
      narrative: debrief?.narrative ?? null,
      citation_tokens: debrief?.citation_tokens ?? [],
      counts: lab.counts,
      observations,
      claims: lab.claims,
      evidence: lab.evidence,
      source_dependencies: lab.source_dependencies,
      contradictions: lab.contradictions,
    },
    null,
    2,
  );
}

// ---- main component --------------------------------------------------------
export default function EvidenceLaboratory({
  dossier,
  debrief,
  laboratory,
  onReviewed,
}: {
  dossier: DossierDetail;
  debrief: DebriefResult | null;
  laboratory: Laboratory;
  onReviewed?: () => void;
}) {
  const [observations, setObservations] = useState(laboratory.observations);
  const evidence = laboratory.evidence;
  const claims = laboratory.claims;

  useEffect(() => {
    setObservations(laboratory.observations);
  }, [laboratory.observations]);

  const [selectedId, setSelectedId] = useState<string | null>(evidence[0]?.id ?? null);
  const [tab, setTab] = useState<"transcript" | "ocr" | "timeline">("transcript");
  const [currentTime, setCurrentTime] = useState(0);
  const [reviewingId, setReviewingId] = useState<string | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const selected: LabEvidence | undefined =
    evidence.find((e) => e.id === selectedId) ?? evidence[0];

  const selectedObservations = useMemo(
    () => observations.filter((o) => !selected || o.evidence_id === selected.id),
    [observations, selected],
  );

  const transcript = useMemo(
    () =>
      selectedObservations
        .filter((o) => o.observation_type === "transcript_segment")
        .sort((a, b) => (a.timestamp_start ?? 0) - (b.timestamp_start ?? 0)),
    [selectedObservations],
  );

  const ocrLines = useMemo(
    () =>
      selectedObservations.filter((o) =>
        ["ocr_line", "document_page", "document_text"].includes(o.observation_type),
      ),
    [selectedObservations],
  );

  const frames = useMemo(
    () =>
      selectedObservations
        .filter((o) => o.observation_type === "scene_change" && typeof o.data?.thumbnail_key === "string")
        .map((o) => ({ key: String(o.data.thumbnail_key), timestamp: o.timestamp_start })),
    [selectedObservations],
  );

  const timeline = useMemo(
    () =>
      [...selectedObservations].sort((a, b) => {
        const ta = a.timestamp_start ?? (a.page_number != null ? a.page_number : Infinity);
        const tb = b.timestamp_start ?? (b.page_number != null ? b.page_number : Infinity);
        return (ta as number) - (tb as number);
      }),
    [selectedObservations],
  );

  const activeSegmentIndex = useMemo(() => {
    let index = -1;
    for (let i = 0; i < transcript.length; i += 1) {
      if ((transcript[i].timestamp_start ?? 0) <= currentTime + 0.25) index = i;
      else break;
    }
    return index;
  }, [transcript, currentTime]);

  function seek(seconds: number | null | undefined) {
    if (seconds == null) return;
    const el: HTMLMediaElement | null = videoRef.current ?? audioRef.current;
    if (!el) return;
    try {
      el.currentTime = seconds;
      setCurrentTime(seconds);
      void el.play().catch(() => undefined);
    } catch {
      /* media not seekable yet — ignore */
    }
  }

  async function review(
    observation: Observation,
    status: "analyst_reviewed" | "analyst_corrected" | "rejected",
    correctedText?: string,
  ) {
    setReviewingId(observation.id);
    setReviewError(null);
    try {
      const updated = await reviewObservation(dossier.id, observation.id, status, {
        note:
          status === "rejected"
            ? "Rejected during laboratory review."
            : status === "analyst_corrected"
              ? "Corrected during laboratory review."
              : "Verified during laboratory review.",
        ...(status === "analyst_corrected" ? { corrected_text: correctedText } : {}),
      });
      setObservations((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      onReviewed?.();
    } catch (err) {
      setReviewError(err instanceof Error ? err.message : "Could not record the review.");
    } finally {
      setReviewingId(null);
    }
  }

  const awaitingCount = observations.filter((o) => o.review_status === "machine_generated").length;
  const reviewedCount = observations.length - awaitingCount;
  const exportReady = Boolean(debrief);
  const slug = dossier.id.slice(0, 8);

  function handleExport(kind: "md" | "json") {
    if (!debrief) return;
    if (kind === "md") {
      download(`icd203-${slug}.md`, buildMarkdown(dossier, debrief, laboratory, observations), "text/markdown");
    } else {
      download(
        `icd203-${slug}.json`,
        buildJson(dossier, debrief, laboratory, observations),
        "application/json",
      );
    }
  }

  if (evidence.length === 0 && observations.length === 0) {
    return (
      <Panel title="Evidence laboratory" bodyClassName="p-5">
        <EmptyState
          icon={FileSearch}
          message="No media has been processed for this dossier yet. Once reports with video, audio, images or documents are ingested, their extracted observations appear here."
        />
      </Panel>
    );
  }

  const counts = laboratory.counts ?? {};

  return (
    <Panel
      title="Evidence laboratory"
      actions={
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
          <span>{counts.observations ?? observations.length} observations</span>
          <span className="text-ink-700">·</span>
          <span>{counts.frames ?? frames.length} frames</span>
          <span className="text-ink-700">·</span>
          <span className={awaitingCount > 0 ? "text-sky-300" : "text-green-300"}>
            {awaitingCount} awaiting review
          </span>
          {reviewedCount > 0 && (
            <>
              <span className="text-ink-700">·</span>
              <span>{reviewedCount} reviewed</span>
            </>
          )}
        </span>
      }
      bodyClassName="p-0"
    >
      {/* Evidence selector */}
      <div className="flex flex-wrap gap-2 border-b border-ink-800 px-5 py-3">
        {evidence.map((item) => {
          const isSelected = selected?.id === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setSelectedId(item.id);
                setCurrentTime(0);
              }}
              className={`flex items-center gap-2 border px-2.5 py-1.5 font-mono text-[10px] uppercase tracking-[0.12em] transition ${
                isSelected
                  ? "border-saffron-500 bg-saffron-500/10 text-saffron-200"
                  : "border-ink-700 text-ink-400 hover:border-ink-500 hover:text-ink-200"
              }`}
            >
              <KindIcon kind={item.kind} className="h-3.5 w-3.5" />
              <span className="max-w-[14rem] truncate normal-case">
                {item.original_filename ?? item.reference_code ?? item.id.slice(0, 8)}
              </span>
              {item.has_video && <span className="text-saffron-400">video</span>}
              {item.has_audio && !item.has_video && <span className="text-saffron-400">audio</span>}
            </button>
          );
        })}
      </div>

      <div className="grid gap-0 lg:grid-cols-2">
        {/* Left: media + frames */}
        <div className="border-b border-ink-800 px-5 py-4 lg:border-b-0 lg:border-r">
          {selected ? (
            <>
              {selected.has_video ? (
                <video
                  ref={videoRef}
                  src={evidenceContentUrl(selected.id)}
                  controls
                  onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                  className="w-full border border-ink-800 bg-black"
                />
              ) : selected.has_audio ? (
                <div className="border border-ink-800 bg-ink-950">
                  <audio
                    ref={audioRef}
                    src={evidenceContentUrl(selected.id)}
                    controls
                    onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                    className="w-full"
                  />
                </div>
              ) : selected.kind === "image" ? (
                <img
                  src={evidenceContentUrl(selected.id)}
                  alt={selected.original_filename ?? "evidence"}
                  className="w-full border border-ink-800 bg-black object-contain"
                />
              ) : selected.has_pdf ? (
                <iframe
                  src={evidenceContentUrl(selected.id)}
                  title={selected.original_filename ?? "evidence document"}
                  className="h-[26rem] w-full border border-ink-800 bg-white"
                />
              ) : (
                <div className="flex items-center gap-2 border border-ink-800 bg-ink-950 px-3 py-4">
                  <FileText className="h-4 w-4 text-ink-500" />
                  <span className="font-mono text-[11px] text-ink-400">
                    {selected.media_type} — no inline preview; see OCR / text panel.
                  </span>
                </div>
              )}

              <div className="mt-2 flex flex-wrap items-center gap-2">
                <a
                  href={evidenceContentUrl(selected.id)}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 border border-ink-700 px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300"
                >
                  <Download className="h-3 w-3" />
                  Open original file
                </a>
                {selected.thumbnail_key && !selected.has_video && selected.kind !== "image" && (
                  <img
                    src={evidenceDerivativeUrl(selected.id, derivativeName(selected.thumbnail_key))}
                    alt="evidence thumbnail"
                    className="h-16 border border-ink-800 bg-black object-contain"
                  />
                )}
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
                <Label>{selected.media_type}</Label>
                <span className="text-ink-700">·</span>
                <Label>{formatBytes(selected.size_bytes)}</Label>
                <span className="text-ink-700">·</span>
                <Label>sha256:{selected.sha256_prefix}</Label>
                {selected.reference_code && (
                  <>
                    <span className="text-ink-700">·</span>
                    <Label className="text-saffron-400">{selected.reference_code}</Label>
                  </>
                )}
                {selected.observation_count != null && (
                  <>
                    <span className="text-ink-700">·</span>
                    <Label>{selected.observation_count} observations</Label>
                  </>
                )}
                {selected.ingested_at && (
                  <>
                    <span className="text-ink-700">·</span>
                    <Label>ingested {formatDateTime(selected.ingested_at)}</Label>
                  </>
                )}
              </div>

              {selected.full_sha256 && (
                <details className="mt-2">
                  <summary className="cursor-pointer font-mono text-[10px] uppercase tracking-[0.12em] text-ink-500 hover:text-ink-300">
                    Original file integrity hash
                  </summary>
                  <p
                    className="mt-1 break-all font-mono text-[10px] text-ink-600"
                    title="Full SHA-256 of the original artefact"
                  >
                    {selected.full_sha256}
                  </p>
                </details>
              )}

              {selected.processing_history && selected.processing_history.length > 0 && (
                <div className="mt-4">
                  <div className="flex items-center gap-2">
                    <Workflow className="h-3.5 w-3.5 text-ink-500" />
                    <Label>Processing history</Label>
                  </div>
                  <ol className="mt-2 space-y-1.5">
                    {selected.processing_history.map((step, index) => (
                      <li key={`${step.stage}-${index}`} className="flex items-start gap-2.5">
                        <span className="mt-1.5 h-1.5 w-1.5 shrink-0 bg-saffron-400" />
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                            <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-ink-300">
                              {step.stage}
                            </span>
                            {step.engine && (
                              <span className="font-mono text-[10px] text-ink-500">{step.engine}</span>
                            )}
                            {step.at && (
                              <span className="font-mono text-[10px] text-ink-600">
                                {formatDateTime(step.at)}
                              </span>
                            )}
                          </div>
                          {step.detail && (
                            <p className="mt-0.5 text-xs leading-relaxed text-ink-400">{step.detail}</p>
                          )}
                        </div>
                      </li>
                    ))}
                  </ol>
                </div>
              )}

              {frames.length > 0 && (
                <div className="mt-4">
                  <div className="flex items-center gap-2">
                    <ImageIcon className="h-3.5 w-3.5 text-ink-500" />
                    <Label>Extracted frames / scene changes</Label>
                  </div>
                  <div className="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-4">
                    {frames.map((frame, index) => (
                      <button
                        key={`${frame.key}-${index}`}
                        type="button"
                        onClick={() => seek(frame.timestamp)}
                        className="group relative border border-ink-800 transition hover:border-saffron-500"
                        title={frame.timestamp != null ? `Jump to ${clock(frame.timestamp)}` : frame.key}
                      >
                        <img
                          src={evidenceDerivativeUrl(selected.id, derivativeName(frame.key))}
                          alt={`frame ${index + 1}`}
                          className="aspect-video w-full object-cover"
                          loading="lazy"
                        />
                        {frame.timestamp != null && (
                          <span className="absolute bottom-0 right-0 bg-ink-950/90 px-1.5 py-0.5 font-mono text-[9px] text-saffron-300">
                            {clock(frame.timestamp)}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <EmptyState message="No evidence artefacts to display." />
          )}
        </div>

        {/* Right: transcript / OCR / timeline */}
        <div className="flex flex-col">
          <div className="flex border-b border-ink-800">
            {(
              [
                ["transcript", `Transcript (${transcript.length})`],
                ["ocr", `OCR / Text (${ocrLines.length})`],
                ["timeline", `Observations (${selectedObservations.length})`],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={`flex-1 border-b-2 px-3 py-2.5 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] transition ${
                  tab === key
                    ? "border-saffron-500 text-saffron-200"
                    : "border-transparent text-ink-500 hover:text-ink-300"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {reviewError && (
            <p className="border-b border-red-500/30 bg-red-500/10 px-5 py-2 font-mono text-[11px] text-red-300">
              {reviewError}
            </p>
          )}
          <div className="max-h-[28rem] overflow-y-auto px-5 py-4">
            {tab === "transcript" &&
              (transcript.length === 0 ? (
                <p className="text-sm text-ink-500">
                  No transcript segments for this artefact. Speech-to-text runs when a Whisper engine
                  (local or Groq) is available; otherwise no transcript is produced.
                </p>
              ) : (
                <ul className="space-y-2">
                  {transcript.map((segment, index) => (
                    <li key={segment.id}>
                      <button
                        type="button"
                        onClick={() => seek(segment.timestamp_start)}
                        className={`flex w-full items-start gap-3 border-l-2 px-3 py-2 text-left transition ${
                          index === activeSegmentIndex
                            ? "border-saffron-500 bg-saffron-500/10"
                            : "border-ink-800 hover:border-ink-600 hover:bg-ink-800/40"
                        }`}
                      >
                        <span className="mt-0.5 shrink-0 font-mono text-[10px] text-saffron-300">
                          {clock(segment.timestamp_start)}
                        </span>
                        <span className="text-sm leading-relaxed text-ink-200">
                          {segment.observation_text}
                        </span>
                      </button>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 pl-3">
                        <EpistemicTag observation={segment} />
                        <EngineTag observation={segment} />
                        <ReviewStatusTag observation={segment} />
                      </div>
                      <ReviewActions
                        observation={segment}
                        busy={reviewingId === segment.id}
                        onReview={review}
                      />
                    </li>
                  ))}
                </ul>
              ))}

            {tab === "ocr" &&
              (ocrLines.length === 0 ? (
                <p className="text-sm text-ink-500">
                  No OCR or document text lines were extracted from this artefact.
                </p>
              ) : (
                <ul className="space-y-2.5">
                  {ocrLines.map((line) => (
                    <li key={line.id} className="flex items-start gap-3">
                      <button
                        type="button"
                        onClick={() => seek(line.timestamp_start)}
                        disabled={line.timestamp_start == null}
                        className="mt-0.5 shrink-0 font-mono text-[10px] text-saffron-300 disabled:text-ink-600"
                      >
                        {line.page_number != null ? `p.${line.page_number}` : clock(line.timestamp_start)}
                      </button>
                      <div className="min-w-0">
                        <p className="text-sm leading-relaxed text-ink-200">{line.observation_text}</p>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5">
                          <EpistemicTag observation={line} />
                          <EngineTag observation={line} />
                          <ReviewStatusTag observation={line} />
                          {line.confidence != null && (
                            <Label>conf {(line.confidence * 100).toFixed(0)}%</Label>
                          )}
                        </div>
                        <ReviewActions
                          observation={line}
                          busy={reviewingId === line.id}
                          onReview={review}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              ))}

            {tab === "timeline" &&
              (timeline.length === 0 ? (
                <p className="text-sm text-ink-500">No observations recorded for this artefact.</p>
              ) : (
                <ul className="space-y-2.5">
                  {timeline.map((o) => (
                    <li key={o.id} className="flex items-start gap-3">
                      <button
                        type="button"
                        onClick={() => seek(o.timestamp_start)}
                        disabled={o.timestamp_start == null}
                        className="mt-0.5 shrink-0 font-mono text-[10px] text-saffron-300 disabled:text-ink-600"
                      >
                        {locator(o) || "—"}
                      </button>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Label className="text-ink-300">{o.observation_type.replace(/_/g, " ")}</Label>
                          <EpistemicTag observation={o} />
                          <EngineTag observation={o} />
                          <ReviewStatusTag observation={o} />
                        </div>
                        <p className="mt-1 text-sm leading-relaxed text-ink-300">
                          {o.observation_text}
                        </p>
                        <ReviewActions
                          observation={o}
                          busy={reviewingId === o.id}
                          onReview={review}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              ))}
          </div>
        </div>
      </div>

      {/* Claim-level reconciliation & provenance */}
      <div className="border-t border-ink-800">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
          <div className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-saffron-400" />
            <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
              Claim reconciliation &amp; provenance
            </h3>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleExport("md")}
              disabled={!exportReady}
              title={exportReady ? "Download ICD 203 briefing (Markdown)" : "Generate a debrief above first"}
              className="flex items-center gap-1.5 border border-ink-700 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              Export ICD 203 · MD
            </button>
            <button
              type="button"
              onClick={() => handleExport("json")}
              disabled={!exportReady}
              title={exportReady ? "Download ICD 203 briefing (JSON)" : "Generate a debrief above first"}
              className="flex items-center gap-1.5 border border-ink-700 px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-300 transition hover:border-saffron-500 hover:text-saffron-300 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              Export · JSON
            </button>
          </div>
        </div>
        {!exportReady && (
          <p className="px-5 pb-2 font-mono text-[10px] uppercase tracking-[0.12em] text-ink-600">
            Generate an AI debrief above to unlock the ICD 203 export.
          </p>
        )}

        <div className="grid gap-0 border-t border-ink-800 lg:grid-cols-2">
          {/* Claims */}
          <div className="border-b border-ink-800 px-5 py-4 lg:border-b-0 lg:border-r">
            <div className="flex items-center gap-2">
              <Quote className="h-3.5 w-3.5 text-ink-500" />
              <Label>Extracted claims ({claims.length})</Label>
            </div>
            {claims.length === 0 ? (
              <p className="mt-2 text-sm text-ink-500">No discrete claims were extracted.</p>
            ) : (
              <ul className="mt-3 max-h-72 space-y-2 overflow-y-auto">
                {claims.map((c) => (
                  <li key={c.id} className="border border-ink-800 bg-ink-950 px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {c.reference_code && (
                        <Label className="text-saffron-400">{c.reference_code}</Label>
                      )}
                      <Label className="text-ink-300">{c.claim_type}</Label>
                      <Label>{c.source_modality}</Label>
                      {c.stated_certainty && <Label>stated: {c.stated_certainty}</Label>}
                    </div>
                    <p className="mt-1.5 text-sm leading-relaxed text-ink-200">{c.text}</p>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Provenance + contradictions */}
          <div className="px-5 py-4">
            <div className="flex items-center gap-2">
              <Link2 className="h-3.5 w-3.5 text-ink-500" />
              <Label>Source-dependency flags ({laboratory.source_dependencies.length})</Label>
            </div>
            {laboratory.source_dependencies.length === 0 ? (
              <p className="mt-2 text-sm text-ink-500">
                No shared underlying sources detected — linked reports appear independent.
              </p>
            ) : (
              <ul className="mt-3 space-y-2">
                {laboratory.source_dependencies.map((d, index) => (
                  <li
                    key={`${d.kind}-${d.value}-${index}`}
                    className="flex items-start gap-2 border border-saffron-600/40 bg-saffron-500/5 px-3 py-2"
                  >
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-saffron-400" />
                    <div className="min-w-0">
                      <p className="font-mono text-[10px] uppercase tracking-[0.12em] text-saffron-300">
                        {d.kind} · {d.value}
                      </p>
                      <p className="mt-1 text-xs leading-relaxed text-ink-300">
                        Shared by {d.references.join(", ")} — these reports are not independent
                        corroboration.
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-5 flex items-center gap-2">
              <AlertTriangle className="h-3.5 w-3.5 text-ink-500" />
              <Label>Contradiction queue ({laboratory.contradictions.length})</Label>
            </div>
            {laboratory.contradictions.length === 0 ? (
              <p className="mt-2 text-sm text-ink-500">No contradictions queued.</p>
            ) : (
              <ul className="mt-3 space-y-2">
                {laboratory.contradictions.map((c, index) => (
                  <li key={index} className="flex items-start gap-2">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 bg-saffron-400" />
                    <p className="text-sm leading-relaxed text-ink-300">{c}</p>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-5 flex items-center gap-2">
              <Clock className="h-3.5 w-3.5 text-ink-500" />
              <Label>Timeline integrity</Label>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-ink-500">
              {counts.transcript_segments ?? 0} transcript segments · {counts.ocr_lines ?? 0} OCR lines ·{" "}
              {counts.frames ?? 0} frames · {counts.synthetic_observations ?? 0} synthetic rows
              {counts.synthetic_observations ? " (deterministic placeholders, never evidence)" : ""}.
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              <span className="inline-flex items-center gap-1 border border-green-500/40 bg-green-500/10 px-2 py-0.5 font-mono text-[10px] text-green-300">
                <Sparkles className="h-3 w-3" /> real extraction
              </span>
              <span className="inline-flex items-center gap-1 border border-ink-700 bg-ink-950 px-2 py-0.5 font-mono text-[10px] text-ink-400">
                <Workflow className="h-3 w-3" /> synthetic
              </span>
            </div>
          </div>
        </div>
      </div>
    </Panel>
  );
}
