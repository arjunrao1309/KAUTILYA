import { useEffect, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, CircleAlert, Loader2 } from "lucide-react";
import {
  evidenceUrl,
  formatDateTime,
  getReport,
  type ReportDetail,
} from "@/lib/api";
import { EvidenceList, Panel, StatusBadge } from "@/pages/report/ReportUI";

const labelClass =
  "font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-fg-muted";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className={labelClass}>{label}</p>
      <div className="mt-1.5 text-sm text-fg">{children}</div>
    </div>
  );
}

function summarise(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") {
    const json = JSON.stringify(value);
    return json.length > 160 ? `${json.slice(0, 157)}…` : json;
  }
  return String(value);
}

export default function ReportDetailPage() {
  const { referenceCode = "" } = useParams();
  const [report, setReport] = useState<ReportDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    getReport(referenceCode)
      .then((result) => {
        if (active) setReport(result);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load this report.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [referenceCode]);

  if (loading) {
    return (
      <div className="bg-canvas">
        <div className="mx-auto flex max-w-4xl items-center gap-3 px-6 py-24 text-fg-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span className="font-mono text-xs uppercase tracking-[0.16em]">Loading report…</span>
        </div>
      </div>
    );
  }

  if (error || !report) {
    return (
      <div className="bg-canvas">
        <div className="mx-auto max-w-2xl px-6 py-24">
          <div className="flex items-start gap-3 border border-red-200 bg-red-50 p-5 text-sm text-red-800">
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error || "Report not found."}</span>
          </div>
          <Link
            to="/dashboard"
            className="mt-6 inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.16em] text-fg-muted hover:text-ink-950"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to console
          </Link>
        </div>
      </div>
    );
  }

  const pipeline = report.pipeline ?? {};

  return (
    <div className="bg-canvas">
      <div className="mx-auto max-w-4xl px-6 py-14">
        <Link
          to="/dashboard"
          className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.16em] text-fg-muted transition hover:text-ink-950"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to console
        </Link>

        <div className="mt-8 flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="font-mono text-xs uppercase tracking-[0.2em] text-saffron-600">
              {report.reference_code}
            </p>
            <h1 className="mt-3 font-display text-3xl font-bold tracking-tight text-fg">
              {report.title ?? "Untitled report"}
            </h1>
          </div>
          <StatusBadge status={report.status} />
        </div>

        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Category">{report.category ?? "—"}</Field>
          <Field label="Location">{report.incident_location ?? "—"}</Field>
          <Field label="Incident time">{formatDateTime(report.incident_at)}</Field>
          <Field label="Filed at">{formatDateTime(report.created_at)}</Field>
        </div>

        <div className="mt-8">
          <Panel title="Narrative">
            <p className="whitespace-pre-wrap text-sm leading-7 text-fg">
              {report.description ?? "No narrative was submitted."}
            </p>
          </Panel>
        </div>

        <div className="mt-6">
          <Panel title={`Evidence (${report.evidence.length})`}>
            <EvidenceList
              evidence={report.evidence}
              urlFor={(id) => evidenceUrl(report.reference_code ?? referenceCode, id)}
            />
          </Panel>
        </div>

        {Object.keys(pipeline).length > 0 && (
          <div className="mt-6">
            <Panel title="Intake pipeline">
              <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
                {Object.entries(pipeline).map(([key, value]) => (
                  <div key={key} className="flex justify-between gap-4 border-b border-line pb-2">
                    <dt className="font-mono text-[11px] uppercase tracking-[0.12em] text-fg-muted">
                      {key.replace(/_/g, " ")}
                    </dt>
                    <dd className="truncate font-mono text-[11px] text-fg" title={summarise(value)}>
                      {summarise(value)}
                    </dd>
                  </div>
                ))}
              </dl>
            </Panel>
          </div>
        )}

        <p className="mt-8 border-l-2 border-saffron-400 pl-4 text-xs leading-relaxed text-fg-muted">
          Statuses shown here reflect intake processing only. Assessment, correlation and any
          actioning happen inside the isolated analyst workstation and are never exposed to the
          reporting citizen.
        </p>
      </div>
    </div>
  );
}
