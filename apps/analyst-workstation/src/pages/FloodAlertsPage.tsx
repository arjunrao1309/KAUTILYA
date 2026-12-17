import { useEffect, useState } from "react";
import { Activity, Clock, Loader2, MapPin, Waves } from "lucide-react";
import { listFloodAlerts, formatDateTime, type FloodAlert } from "@/lib/api";
import { EmptyState, Label, Panel } from "@/components/ui";

export default function FloodAlertsPage() {
  const [alerts, setAlerts] = useState<FloodAlert[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    listFloodAlerts()
      .then((data) => {
        if (active) setAlerts(Array.isArray(data) ? data : []);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load flood alerts.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="space-y-6">
      <header className="border-b border-ink-800 pb-4">
        <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
          Integrity monitoring
        </p>
        <h1 className="mt-1.5 flex items-center gap-2 font-display text-2xl font-bold text-ink-50">
          <Waves className="h-6 w-6 text-saffron-400" />
          Flood alerts
        </h1>
      </header>

      <Panel title="What is an information-flooding attack" bodyClassName="p-5">
        <p className="max-w-3xl text-sm leading-relaxed text-ink-400">
          An information-flooding attack is a burst of low-correlation reports concentrated around a
          single location and time window. Individually they look unremarkable, but their volume is
          the weapon: it dilutes analyst attention, buries the genuinely correlated signals, and
          stretches triage capacity. KAUTILYA detects these bursts automatically and raises an alert
          so the officer can discount the noise rather than be consumed by it.
        </p>
      </Panel>

      {loading && (
        <div className="flex items-center gap-3 py-16 text-ink-400">
          <Loader2 className="h-5 w-5 animate-spin text-saffron-400" />
          <span className="font-mono text-xs uppercase tracking-[0.16em]">
            Scanning for volume anomalies…
          </span>
        </div>
      )}

      {!loading && error && (
        <Panel title="Alert feed">
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </Panel>
      )}

      {!loading && !error && alerts.length === 0 && (
        <EmptyState
          icon={Activity}
          message="No information-flooding activity detected. No location is currently receiving an anomalous burst of low-correlation reports."
        />
      )}

      {!loading && !error && alerts.length > 0 && (
        <ul className="space-y-3">
          {alerts.map((alert) => (
            <li key={alert.id}>
              <Panel className="border-saffron-600/40">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="flex items-start gap-3">
                    <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center border border-saffron-600/60 bg-saffron-500/10 text-saffron-300">
                      <Waves className="h-4 w-4" />
                    </span>
                    <div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                        <span className="flex items-center gap-1.5 text-sm font-semibold text-ink-100">
                          <MapPin className="h-3.5 w-3.5 text-ink-500" />
                          {alert.location ?? "Unknown location"}
                        </span>
                        <span className="flex items-center gap-1.5">
                          <Clock className="h-3.5 w-3.5 text-ink-600" />
                          <Label>{formatDateTime(alert.created_at)}</Label>
                        </span>
                      </div>
                      <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-300">
                        {alert.assessment}
                      </p>
                    </div>
                  </div>
                  <div className="text-right">
                    <p className="font-display text-3xl font-bold text-saffron-400">
                      {alert.count}
                    </p>
                    <p className="font-mono text-[9px] uppercase tracking-[0.14em] text-ink-500">
                      reports burst
                    </p>
                    <p className="mt-2 font-mono text-[10px] text-ink-500">
                      {alert.submission_ids?.length ?? 0} member submissions
                    </p>
                  </div>
                </div>
              </Panel>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
