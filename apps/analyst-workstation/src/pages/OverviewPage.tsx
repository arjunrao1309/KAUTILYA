import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Activity, ChevronRight, Info, Loader2, ShieldAlert } from "lucide-react";
import { getOverview, formatDateTime, type Overview } from "@/lib/api";
import { EmptyState, Label, Panel, Stat, StatusPill } from "@/components/ui";
import { ProviderChip } from "@/components/AiBadges";

export default function OverviewPage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    getOverview()
      .then((data) => {
        if (active) setOverview(data);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load overview.");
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
        <span className="font-mono text-xs uppercase tracking-[0.16em]">
          Assembling situation picture…
        </span>
      </div>
    );
  }

  if (error) {
    return (
      <Panel title="Situation overview">
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      </Panel>
    );
  }

  if (!overview) {
    return <EmptyState message="No overview data is available." />;
  }

  const c = overview.counts ?? ({} as Overview["counts"]);
  const recentDossiers = overview.recent_dossiers ?? [];
  const recentSubmissions = overview.recent_submissions ?? [];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-ink-800 pb-4">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
            ATOIU · Operations
          </p>
          <h1 className="mt-1.5 font-display text-2xl font-bold text-ink-50">
            Situation Overview
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-saffron-400" />
          <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
            Live correlation engine
          </span>
        </div>
      </header>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-7">
        <Stat label="Submissions" value={c.submissions ?? 0} />
        <Stat label="Processed" value={c.processed ?? 0} />
        <Stat label="Dossiers" value={c.dossiers ?? 0} />
        <Stat label="Evidence items" value={c.evidence ?? 0} />
        <Stat label="Open link proposals" value={c.open_links ?? 0} />
        <Stat label="Flood alerts" value={c.flood_alerts ?? 0} />
        <Stat label="OSINT items" value={c.osint_items ?? 0} />
      </div>

      <div className="flex items-start gap-3 border border-ink-800 bg-ink-900 px-4 py-3">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-saffron-400" />
        <p className="text-sm leading-relaxed text-ink-400">
          {overview.llm_enabled ? (
            <>
              Language model active — provider{" "}
              <span className="font-mono text-saffron-300">{overview.llm_provider}</span>. Debriefs
              and corridor chat are model-assisted.
            </>
          ) : (
            <>
              Running the{" "}
              <span className="text-ink-100">deterministic offline engine</span> — provider{" "}
              <span className="font-mono text-saffron-300">{overview.llm_provider}</span>. Narratives
              are assembled from templates and signals without a live model.
            </>
          )}
        </p>
      </div>

      {/* Intelligence engine inventory — every model-backed capability, and how
          to light it up. Deterministic fallbacks are labelled as such. */}
      <Panel title="Intelligence engine" bodyClassName="p-5">
        <div className="grid gap-5 lg:grid-cols-3">
          <div>
            <Label>Model providers</Label>
            <div className="mt-2.5 flex flex-wrap gap-1.5">
              {(overview.providers ?? []).length === 0 ? (
                <span className="font-mono text-[11px] text-ink-500">No inventory reported.</span>
              ) : (
                (overview.providers ?? []).map((p) => (
                  <ProviderChip
                    key={p.name}
                    name={p.name}
                    configured={p.configured}
                    kind={p.kind}
                    textModel={p.text_model}
                  />
                ))
              )}
            </div>
            <p className="mt-2.5 text-xs leading-relaxed text-ink-500">
              Green = keyed or reachable. Drop a{" "}
              <span className="font-mono text-ink-300">GROQ_API_KEY</span> or{" "}
              <span className="font-mono text-ink-300">GEMINI_API_KEY</span> into{" "}
              <span className="font-mono text-ink-300">infra/.env</span> to activate hosted inference.
            </p>
          </div>

          <div>
            <Label>Embedding backend</Label>
            <p className="mt-2.5 font-mono text-xs text-ink-200">
              {overview.embedding ? overview.embedding.backend : "—"}
            </p>
            <p className="mt-1.5 font-mono text-[11px] text-ink-500">
              {overview.embedding ? overview.embedding.model : "not reported"}
              {overview.embedding ? ` · ${overview.embedding.dim}-d` : ""}
            </p>
            {overview.embedding?.fallback_model && (
              <p className="mt-1.5 font-mono text-[11px] text-ink-600">
                fallback: {overview.embedding.fallback_model}
              </p>
            )}
          </div>

          <div>
            <Label>Vector store</Label>
            <p className="mt-2.5 font-mono text-xs text-ink-200">
              {overview.vector_store ? overview.vector_store.backend : "—"}
            </p>
            <p className="mt-1.5 font-mono text-[11px] text-ink-500">
              {overview.vector_store?.collection ?? "no collection"}
              {overview.vector_store && overview.vector_store.available === false ? " · offline" : ""}
            </p>
          </div>
        </div>
      </Panel>

      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="Recent dossiers" bodyClassName="p-0">
          {recentDossiers.length === 0 ? (
            <div className="p-5">
              <EmptyState message="No dossiers have been assembled yet. They form automatically as reports correlate." />
            </div>
          ) : (
            <ul className="divide-y divide-ink-800">
              {recentDossiers.map((d) => (
                <li key={d.id}>
                  <Link
                    to={`/dossiers/${d.id}`}
                    className="flex items-center justify-between gap-3 px-5 py-3.5 transition hover:bg-ink-800/60"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-ink-100">{d.title}</p>
                      <p className="mt-1 flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                        v{d.version}
                        <span className="text-ink-700">·</span>
                        {formatDateTime(d.updated_at)}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <StatusPill status={d.status} />
                      <ChevronRight className="h-4 w-4 text-ink-600" />
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <Panel title="Recent submissions" bodyClassName="p-0">
          {recentSubmissions.length === 0 ? (
            <div className="p-5">
              <EmptyState message="No citizen submissions have arrived yet." />
            </div>
          ) : (
            <ul className="divide-y divide-ink-800">
              {recentSubmissions.map((s) => (
                <li key={s.id} className="px-5 py-3.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-saffron-300">
                        {s.reference_code ?? "UNASSIGNED"}
                      </p>
                      <p className="mt-1 truncate text-sm text-ink-100">
                        {s.title ?? "Untitled report"}
                      </p>
                      <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                        <Label>{s.category_label ?? s.category ?? "uncategorised"}</Label>
                        <span className="text-ink-700">·</span>
                        <Label>via {s.channel}</Label>
                        <span className="text-ink-700">·</span>
                        <Label>{formatDateTime(s.created_at)}</Label>
                      </p>
                    </div>
                    <StatusPill status={s.status} className="shrink-0" />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </div>
  );
}
