import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, Loader2, ShieldAlert, XCircle } from "lucide-react";
import { listAudit, verifyAudit, formatDateTime, type AuditEventRow, type AuditVerify } from "@/lib/api";
import { EmptyState, Label, Panel } from "@/components/ui";

const PAGE = 100;

export default function AdminAuditPage() {
  const [events, setEvents] = useState<AuditEventRow[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [actionFilter, setActionFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [verification, setVerification] = useState<AuditVerify | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listAudit({
        action: actionFilter.trim() || undefined,
        limit: PAGE,
        offset,
      });
      setEvents(data.items);
      setTotal(data.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load the audit trail.");
    } finally {
      setLoading(false);
    }
  }, [actionFilter, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleVerify() {
    setVerifying(true);
    setError(null);
    try {
      setVerification(await verifyAudit());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Chain verification failed.");
    } finally {
      setVerifying(false);
    }
  }

  const shown = events.length;
  const rangeStart = total === 0 ? 0 : offset + 1;
  const rangeEnd = offset + shown;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-ink-800 pb-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
            ATOIU · Administration
          </p>
          <h1 className="mt-1.5 font-display text-2xl font-bold text-ink-50">Audit Access</h1>
        </div>
        <button
          type="button"
          onClick={handleVerify}
          disabled={verifying}
          className="flex items-center gap-1.5 border border-saffron-600/60 px-4 py-2 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-saffron-300 transition hover:bg-saffron-500/10 disabled:opacity-60"
        >
          {verifying ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}
          Verify chain integrity
        </button>
      </header>

      {error && (
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      )}

      {verification && (
        <div
          className={`flex items-start gap-3 border px-4 py-3 ${
            verification.intact
              ? "border-green-500/50 bg-green-500/10"
              : "border-red-500/60 bg-red-500/10"
          }`}
        >
          {verification.intact ? (
            <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-green-400" />
          ) : (
            <XCircle className="mt-0.5 h-5 w-5 shrink-0 text-red-400" />
          )}
          <div>
            <p
              className={`font-mono text-[11px] font-semibold uppercase tracking-[0.14em] ${
                verification.intact ? "text-green-300" : "text-red-300"
              }`}
            >
              {verification.intact
                ? `Chain intact — ${verification.events_checked} events verified`
                : `Chain broken at sequence ${verification.first_bad_seq}`}
            </p>
            <p className="mt-1 text-xs text-ink-400">
              Recomputed hash-chain at {formatDateTime(verification.verified_at)}. This check is
              itself written to the audit log.
            </p>
          </div>
        </div>
      )}

      <Panel
        title="Audit trail"
        actions={
          <div className="flex items-center gap-2">
            <input
              value={actionFilter}
              onChange={(e) => {
                setActionFilter(e.target.value);
                setOffset(0);
              }}
              placeholder="filter by action…"
              className="w-44 border border-ink-700 bg-ink-950 px-2.5 py-1.5 font-mono text-[11px] text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
            />
          </div>
        }
        bodyClassName="p-0"
      >
        {loading ? (
          <div className="flex items-center gap-3 p-5 text-ink-400">
            <Loader2 className="h-4 w-4 animate-spin text-saffron-400" />
            <span className="font-mono text-[11px] uppercase tracking-[0.16em]">Reading audit trail…</span>
          </div>
        ) : events.length === 0 ? (
          <div className="p-5">
            <EmptyState message="No audit events match this filter." />
          </div>
        ) : (
          <ul className="divide-y divide-ink-800">
            {events.map((event) => (
              <li key={event.seq} className="px-5 py-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[10px] text-ink-600">#{event.seq}</span>
                    <span className="font-mono text-xs font-semibold text-saffron-300">
                      {event.action}
                    </span>
                    {event.target_type && (
                      <Label>
                        {event.target_type}
                        {event.target_id ? `:${event.target_id.slice(0, 8)}` : ""}
                      </Label>
                    )}
                  </div>
                  <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                    {formatDateTime(event.occurred_at)}
                  </span>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                  <Label>{event.actor_service ?? "unknown service"}</Label>
                  {event.actor_id && (
                    <>
                      <span className="text-ink-700">·</span>
                      <Label>actor {event.actor_id.slice(0, 8)}</Label>
                    </>
                  )}
                  {event.purpose && (
                    <>
                      <span className="text-ink-700">·</span>
                      <span className="text-xs text-ink-400">{event.purpose}</span>
                    </>
                  )}
                </div>
                {event.details && Object.keys(event.details).length > 0 && (
                  <p className="mt-1.5 break-all font-mono text-[10px] text-ink-500">
                    {JSON.stringify(event.details)}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <div className="flex items-center justify-between">
        <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
          Showing {rangeStart}–{rangeEnd} of {total}
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={offset === 0 || loading}
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
            className="flex items-center gap-1 border border-ink-700 px-3 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-300 transition hover:border-ink-500 disabled:opacity-40"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Newer
          </button>
          <button
            type="button"
            disabled={rangeEnd >= total || loading}
            onClick={() => setOffset(offset + PAGE)}
            className="flex items-center gap-1 border border-ink-700 px-3 py-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-300 transition hover:border-ink-500 disabled:opacity-40"
          >
            Older
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
}
