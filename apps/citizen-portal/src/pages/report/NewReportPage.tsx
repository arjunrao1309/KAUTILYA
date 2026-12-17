import { useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CircleAlert,
  Loader2,
  Paperclip,
  ShieldCheck,
  Trash2,
  UploadCloud,
} from "lucide-react";
import {
  createReport,
  formatBytes,
  getReportMeta,
  type ReportCreated,
  type ReportMeta,
} from "@/lib/api";
import { useSession } from "@/auth/SessionContext";
import { KindIcon, Panel } from "@/pages/report/ReportUI";

const fieldClass =
  "mt-2 block w-full rounded-sm border border-line bg-white px-4 py-3 text-[14px] text-fg outline-none transition placeholder:text-ink-400 focus:border-ink-950 focus:ring-2 focus:ring-ink-950/5";

const labelClass =
  "font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-fg-muted";

function kindOf(file: File): string {
  const type = file.type.toLowerCase();
  if (type.startsWith("image/")) return "image";
  if (type.startsWith("audio/")) return "audio";
  if (type.startsWith("video/")) return "video";
  if (type.startsWith("text/")) return "text";
  if (type.includes("pdf") || type.includes("word") || type.includes("sheet") || type.includes("presentation"))
    return "document";
  return "other";
}

export default function NewReportPage() {
  const { verification } = useSession();
  const inputRef = useRef<HTMLInputElement>(null);

  const [meta, setMeta] = useState<ReportMeta | null>(null);
  const [metaError, setMetaError] = useState("");

  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("");
  const [description, setDescription] = useState("");
  const [location, setLocation] = useState("");
  const [incidentAt, setIncidentAt] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);

  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [created, setCreated] = useState<ReportCreated | null>(null);

  useEffect(() => {
    let active = true;
    getReportMeta()
      .then((result) => {
        if (!active) return;
        setMeta(result);
        setCategory((current) => current || result.categories[0]?.value || "");
      })
      .catch((err) => {
        if (active) setMetaError(err instanceof Error ? err.message : "Could not load the report form.");
      });
    return () => {
      active = false;
    };
  }, []);

  const maxFiles = meta?.max_files ?? 10;
  const maxBytes = meta?.max_file_bytes ?? 200 * 1024 * 1024;
  const totalBytes = useMemo(() => files.reduce((sum, file) => sum + file.size, 0), [files]);

  function addFiles(incoming: FileList | File[]) {
    setError("");
    const next = [...files];
    for (const file of Array.from(incoming)) {
      if (next.length >= maxFiles) {
        setError(`You can attach at most ${maxFiles} files.`);
        break;
      }
      if (file.size > maxBytes) {
        setError(`"${file.name}" is ${formatBytes(file.size)} — larger than the ${formatBytes(maxBytes)} limit.`);
        continue;
      }
      if (next.some((existing) => existing.name === file.name && existing.size === file.size)) {
        continue;
      }
      next.push(file);
    }
    setFiles(next);
  }

  function onFileInput(event: ChangeEvent<HTMLInputElement>) {
    if (event.target.files) addFiles(event.target.files);
    event.target.value = "";
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files) addFiles(event.dataTransfer.files);
  }

  function removeFile(index: number) {
    setFiles((current) => current.filter((_, position) => position !== index));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    if (title.trim().length < 4) {
      setError("Give the report a short descriptive title (at least 4 characters).");
      return;
    }
    if (!category) {
      setError("Choose the category that best matches what you observed.");
      return;
    }
    if (description.trim().length < 12) {
      setError("Describe what you observed in at least 12 characters.");
      return;
    }
    if (location.trim().length < 2) {
      setError("Provide the location where the activity occurred.");
      return;
    }

    setSubmitting(true);
    try {
      const result = await createReport({
        title: title.trim(),
        category,
        description: description.trim(),
        incident_location: location.trim(),
        incident_at: incidentAt ? new Date(incidentAt).toISOString() : undefined,
        jurisdiction: jurisdiction.trim() || undefined,
        files,
      });
      setCreated(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The report could not be submitted.");
    } finally {
      setSubmitting(false);
    }
  }

  if (created) {
    return (
      <div className="bg-canvas">
        <div className="mx-auto max-w-2xl px-6 py-20">
          <div className="border border-line bg-surface p-10 text-center">
            <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-green-50 text-green-700">
              <CheckCircle2 className="h-7 w-7" />
            </div>
            <h1 className="mt-6 font-display text-3xl font-bold tracking-tight text-fg">
              Report submitted
            </h1>
            <p className="mt-3 text-sm leading-6 text-fg-muted">
              Your report is now in the intake pipeline. It has been secured, hashed for
              integrity, and queued for correlation with other reports.
            </p>

            <div className="mt-7 border border-line bg-canvas p-5 text-left">
              <p className={labelClass}>Reference code</p>
              <p className="mt-1.5 font-mono text-xl font-semibold tracking-wide text-fg">
                {created.reference_code}
              </p>
              <div className="mt-4 grid grid-cols-2 gap-4 text-sm">
                <div>
                  <p className={labelClass}>Status</p>
                  <p className="mt-1 text-fg">{created.status}</p>
                </div>
                <div>
                  <p className={labelClass}>Evidence attached</p>
                  <p className="mt-1 text-fg">{created.evidence.length} file(s)</p>
                </div>
              </div>
            </div>

            <div className="mt-7 flex flex-col justify-center gap-3 sm:flex-row">
              <Link
                to={`/reports/${created.reference_code}`}
                className="inline-flex items-center justify-center gap-2 border border-ink-950 bg-ink-950 px-5 py-3 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-white transition hover:bg-ink-800"
              >
                View report
                <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                to="/dashboard"
                className="inline-flex items-center justify-center gap-2 border border-line px-5 py-3 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-fg transition hover:border-ink-950"
              >
                Back to console
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  const vettingPending = verification !== null && verification.citizen_status !== "active";

  return (
    <div className="bg-canvas">
      <div className="mx-auto max-w-3xl px-6 py-14">
        <Link
          to="/dashboard"
          className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.16em] text-fg-muted transition hover:text-ink-950"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to console
        </Link>

        <p className="mt-8 font-mono text-xs uppercase tracking-[0.2em] text-saffron-600">
          New Submission
        </p>
        <h1 className="mt-3 font-display text-3xl font-bold tracking-tight text-fg sm:text-4xl">
          File a suspicious-activity report
        </h1>
        <p className="mt-3 max-w-2xl text-sm leading-relaxed text-fg-muted">
          Attach anything you have — photographs, video, audio, documents or written notes. Every
          item is stored with a hash of its contents so its integrity can be proven later.
        </p>

        {metaError && (
          <div className="mt-8 flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm text-red-800">
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{metaError}</span>
          </div>
        )}

        {vettingPending && (
          <div className="mt-8 flex items-start gap-3 border border-saffron-300 bg-saffron-50 p-5 text-sm leading-6 text-saffron-700">
            <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0" />
            <span>
              You can submit this report now. Your account is still pending verification — reports
              from unverified accounts are accepted and labelled with an unverified source rating
              in the intelligence pipeline.
            </span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-8 flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm text-red-800"
          >
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={submit} className="mt-8 space-y-6">
          <Panel title="What did you observe">
            <div className="space-y-5">
              <label className="block">
                <span className={labelClass}>Report title</span>
                <input
                  className={fieldClass}
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="e.g. Armed individual loitering near metro exit"
                  maxLength={200}
                  required
                />
              </label>

              <div className="grid gap-5 sm:grid-cols-2">
                <label className="block">
                  <span className={labelClass}>Category</span>
                  <select
                    className={fieldClass}
                    value={category}
                    onChange={(event) => setCategory(event.target.value)}
                    required
                  >
                    {(meta?.categories ?? []).map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block">
                  <span className={labelClass}>When did it happen</span>
                  <input
                    className={fieldClass}
                    type="datetime-local"
                    value={incidentAt}
                    onChange={(event) => setIncidentAt(event.target.value)}
                  />
                </label>
              </div>

              <label className="block">
                <span className={labelClass}>Description</span>
                <textarea
                  className={`${fieldClass} min-h-[140px] resize-y leading-relaxed`}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="Describe what you saw, who was involved, and anything unusual."
                  maxLength={20000}
                  required
                />
              </label>

              <div className="grid gap-5 sm:grid-cols-2">
                <label className="block">
                  <span className={labelClass}>Location</span>
                  <input
                    className={fieldClass}
                    value={location}
                    onChange={(event) => setLocation(event.target.value)}
                    placeholder="City, area or landmark"
                    maxLength={300}
                    required
                  />
                </label>

                <label className="block">
                  <span className={labelClass}>Jurisdiction (optional)</span>
                  <input
                    className={fieldClass}
                    value={jurisdiction}
                    onChange={(event) => setJurisdiction(event.target.value)}
                    placeholder="District / state"
                    maxLength={64}
                  />
                </label>
              </div>
            </div>
          </Panel>

          <Panel
            title={`Evidence (${files.length}/${maxFiles})`}
            actions={
              <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-fg-muted">
                {formatBytes(totalBytes)} total
              </span>
            }
          >
            <div
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={`flex flex-col items-center justify-center border border-dashed px-6 py-10 text-center transition ${
                dragging ? "border-saffron-400 bg-saffron-50" : "border-line bg-canvas"
              }`}
            >
              <UploadCloud className="h-7 w-7 text-ink-400" />
              <p className="mt-3 text-sm text-fg">
                Drag files here, or{" "}
                <button
                  type="button"
                  onClick={() => inputRef.current?.click()}
                  className="font-semibold text-ink-950 underline underline-offset-4"
                >
                  browse
                </button>
              </p>
              <p className="mt-1.5 text-xs text-fg-muted">
                Images, video, audio, documents or text · up to {maxFiles} files ·{" "}
                {formatBytes(maxBytes)} each
              </p>
              <input
                ref={inputRef}
                type="file"
                multiple
                className="hidden"
                onChange={onFileInput}
              />
            </div>

            {files.length > 0 && (
              <ul className="mt-4 divide-y divide-line">
                {files.map((file, index) => (
                  <li key={`${file.name}-${index}`} className="flex items-center gap-3 py-2.5">
                    <span className="flex h-8 w-8 shrink-0 items-center justify-center border border-line bg-canvas text-fg-muted">
                      <KindIcon kind={kindOf(file)} className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm text-fg">{file.name}</p>
                      <p className="font-mono text-[11px] text-fg-muted">{formatBytes(file.size)}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeFile(index)}
                      className="shrink-0 text-ink-400 transition hover:text-red-700"
                      aria-label={`Remove ${file.name}`}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </li>
                ))}
              </ul>
            )}

            {files.length === 0 && (
              <p className="mt-4 flex items-center gap-2 text-xs text-fg-muted">
                <Paperclip className="h-3.5 w-3.5" />
                Evidence is optional, but a report with media is far easier to act on.
              </p>
            )}
          </Panel>

          <div className="flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
            <Link
              to="/dashboard"
              className="inline-flex items-center justify-center border border-line px-5 py-3 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-fg transition hover:border-ink-950"
            >
              Cancel
            </Link>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center justify-center gap-2 border border-ink-950 bg-ink-950 px-6 py-3 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-white transition hover:bg-ink-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Submitting…
                </>
              ) : (
                <>
                  Submit report
                  <ArrowRight className="h-4 w-4" />
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
