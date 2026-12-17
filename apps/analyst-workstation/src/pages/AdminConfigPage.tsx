import { useEffect, useState } from "react";
import { Loader2, Settings2, ShieldAlert } from "lucide-react";
import { getSystemConfig, formatBytes, type SystemConfig } from "@/lib/api";
import { Panel } from "@/components/ui";

function Row({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="flex items-center justify-between gap-4 border-b border-ink-800 px-5 py-3 last:border-b-0">
      <span className="font-mono text-[11px] uppercase tracking-[0.14em] text-ink-500">{label}</span>
      <span className="font-mono text-sm text-ink-100">{value}</span>
    </div>
  );
}

export default function AdminConfigPage() {
  const [config, setConfig] = useState<SystemConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    getSystemConfig()
      .then((data) => {
        if (active) setConfig(data);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load configuration.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading) {
    return (
      <div className="flex items-center gap-3 py-20 text-ink-400">
        <Loader2 className="h-5 w-5 animate-spin text-saffron-400" />
        <span className="font-mono text-xs uppercase tracking-[0.16em]">Reading configuration…</span>
      </div>
    );
  }

  if (error || !config) {
    return (
      <Panel title="System configuration">
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">
            {error ?? "No configuration available."}
          </p>
        </div>
      </Panel>
    );
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-ink-800 pb-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
            ATOIU · Administration
          </p>
          <h1 className="mt-1.5 font-display text-2xl font-bold text-ink-50">System Configuration</h1>
        </div>
        <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
          <Settings2 className="h-3.5 w-3.5" />
          Read-only snapshot
        </span>
      </header>

      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="AI environment" bodyClassName="p-0">
          <Row label="LLM provider" value={config.llm_provider} />
          <Row label="LLM enabled" value={config.llm_enabled ? "yes" : "no (offline engine)"} />
          <Row label="Embedding dimensions" value={config.embedding_dim} />
          <Row label="Admin role" value={config.admin_role} />
        </Panel>

        <Panel title="The Grinder" bodyClassName="p-0">
          <Row label="Link candidate threshold" value={config.link_candidate_threshold} />
          <Row label="Link machine threshold" value={config.link_machine_threshold} />
          <Row label="Correlation window (hours)" value={config.correlation_time_window_hours} />
          <Row label="Flood window (minutes)" value={config.flood_window_minutes} />
          <Row label="Flood burst count" value={config.flood_burst_count} />
        </Panel>

        <Panel title="Intake & sessions" bodyClassName="p-0">
          <Row label="Max evidence file size" value={formatBytes(config.evidence_max_bytes)} />
          <Row label="Max files per submission" value={config.evidence_max_files} />
          <Row label="Officer session (hours)" value={config.analyst_session_hours} />
          <Row label="Secure cookies" value={config.cookie_secure ? "yes" : "no"} />
        </Panel>

        <Panel title="Collection" bodyClassName="p-0">
          <Row label="OSINT collection" value={config.osint_enabled ? "enabled" : "disabled"} />
        </Panel>
      </div>

      <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-600">
        Configuration is loaded from the environment at start-up; change infra/.env and restart to
        alter it.
      </p>
    </div>
  );
}
