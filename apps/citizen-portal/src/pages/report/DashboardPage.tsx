import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, CircleAlert, FilePlus2, FolderSearch, ShieldCheck } from "lucide-react";
import { formatDateTime, listReports, type ReportSummary } from "@/lib/api";
import { useSession } from "@/auth/SessionContext";
import { Panel, StatusBadge } from "@/pages/report/ReportUI";

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="border border-line bg-surface p-5">
      <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-fg-muted">
        {label}
      </p>
      <p className="mt-2 font-display text-3xl font-bold tracking-tight text-fg">{value}</p>
    </div>
  );
}

export default function DashboardPage() {
  const { citizen, verification } = useSession();

  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    listReports()
      .then((result) => {
        if (active) setReports(result.items);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load your reports.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const stats = useMemo(() => {
    const evidence = reports.reduce((total, report) => total + report.evidence_count, 0);
    const correlated = reports.filter((report) => report.dossier_id !== null).length;
    return { total: reports.length, evidence, correlated };
  }, [reports]);

  const canSubmit = verification?.can_submit_reports ?? true;
  const vettingPending = verification !== null && verification.citizen_status !== "active";

  return (
    <div className="bg-canvas">
      <div className="mx-auto max-w-6xl px-6 py-14">
        <div className="flex flex-col justify-between gap-6 sm:flex-row sm:items-end">
          <div>
            <p className="font-mono text-xs uppercase tracking-[0.2em] text-saffron-600">
              Citizen Console
            </p>
            <h1 className="mt-3 font-display text-3xl font-bold tracking-tight text-fg sm:text-4xl">
              {citizen ? `Welcome, ${citizen.full_name.split(" ")[0]}` : "Welcome"}
            </h1>
            <p className="mt-3 max-w-xl text-sm leading-relaxed text-fg-muted">
              File reports, attach evidence in any format, and follow what happens to every
              submission you make.
            </p>
          </div>

          <Link
            to="/reports/new"
            className="inline-flex shrink-0 items-center gap-2 border border-ink-950 bg-ink-950 px-5 py-3 font-mono text-xs font-semibold uppercase tracking-[0.16em] text-white transition hover:bg-ink-800"
          >
            <FilePlus2 className="h-4 w-4" />
            File a report
          </Link>
        </div>

        {verification && !canSubmit && (
          <div className="mt-8 flex items-start gap-3 border border-saffron-300 bg-saffron-50 p-5 text-sm leading-6 text-saffron-700">
            <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0" />
            <div>
              <p className="font-semibold">Submission unavailable</p>
              <p className="mt-1">
                Your account is at <strong>{verification.citizen_status}</strong> and cannot submit
                reports. Contact the unit administrator if you believe this is a mistake.
              </p>
            </div>
          </div>
        )}
        {vettingPending && canSubmit && (
          <div className="mt-8 flex items-start gap-3 border border-saffron-300 bg-saffron-50 p-5 text-sm leading-6 text-saffron-700">
            <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0" />
            <div>
              <p className="font-semibold">Verification pending — you can still report</p>
              <p className="mt-1">
                Your account is at <strong>{verification.citizen_status}</strong>. Reports can be
                submitted now; until identity and background verification finish, they are
                labelled with an unverified source rating in the intelligence pipeline.
              </p>
              <Link
                to="/register"
                className="mt-2 inline-flex items-center gap-1 font-semibold underline underline-offset-4"
              >
                Continue verification
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </div>
        )}

        <div className="mt-10 grid gap-4 sm:grid-cols-3">
          <Stat label="Reports filed" value={stats.total} />
          <Stat label="Evidence items" value={stats.evidence} />
          <Stat label="Correlated to a dossier" value={stats.correlated} />
        </div>

        {error && (
          <div
            role="alert"
            className="mt-8 flex items-start gap-3 border border-red-200 bg-red-50 p-4 text-sm text-red-800"
          >
            <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="mt-8">
          <Panel title="Your submissions">
            {loading ? (
              <p className="py-6 text-center font-mono text-xs uppercase tracking-[0.16em] text-fg-muted">
                Loading submissions…
              </p>
            ) : reports.length === 0 ? (
              <div className="flex flex-col items-center gap-3 py-12 text-center">
                <FolderSearch className="h-8 w-8 text-ink-300" />
                <p className="text-sm text-fg-muted">
                  You have not filed any reports yet.
                </p>
                <Link
                  to="/reports/new"
                  className="inline-flex items-center gap-2 border border-line px-4 py-2 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-fg transition hover:border-ink-950"
                >
                  File your first report
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-line">
                      {["Reference", "Title", "Location", "Filed", "Evidence", "Status"].map(
                        (heading) => (
                          <th
                            key={heading}
                            className="pb-2.5 pr-4 font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-fg-muted"
                          >
                            {heading}
                          </th>
                        ),
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {reports.map((report) => (
                      <tr key={report.id} className="border-b border-line last:border-0">
                        <td className="py-3.5 pr-4">
                          <Link
                            to={`/reports/${report.reference_code}`}
                            className="font-mono text-xs font-semibold text-ink-950 underline-offset-4 hover:underline"
                          >
                            {report.reference_code ?? "—"}
                          </Link>
                        </td>
                        <td className="max-w-[16rem] py-3.5 pr-4">
                          <Link
                            to={`/reports/${report.reference_code}`}
                            className="block truncate font-medium text-fg hover:text-ink-950"
                          >
                            {report.title ?? "Untitled"}
                          </Link>
                        </td>
                        <td className="py-3.5 pr-4 text-fg-muted">{report.incident_location ?? "—"}</td>
                        <td className="py-3.5 pr-4 font-mono text-xs text-fg-muted">
                          {formatDateTime(report.created_at)}
                        </td>
                        <td className="py-3.5 pr-4 font-mono text-xs text-fg-muted">
                          {report.evidence_count}
                        </td>
                        <td className="py-3.5">
                          <StatusBadge status={report.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}
