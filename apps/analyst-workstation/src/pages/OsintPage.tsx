import { useState, type FormEvent } from "react";
import { ExternalLink, Info, Loader2, Radar, Search, ShieldAlert } from "lucide-react";
import { osintSearch, type OsintResult } from "@/lib/api";
import { EmptyState, Label, Panel } from "@/components/ui";

function firstString(item: Record<string, unknown>, keys: string[]): string | null {
  for (const key of keys) {
    const value = item[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
}

function OsintItemView({ item }: { item: Record<string, unknown> }) {
  const title =
    firstString(item, ["title", "headline", "name"]) ?? "Untitled open-source record";
  const url = firstString(item, ["url", "link"]);
  const source = firstString(item, ["source", "domain"]);
  const snippet = firstString(item, ["snippet", "description", "summary"]);

  const fallback = Object.entries(item)
    .filter(([, v]) => v !== null && v !== undefined && typeof v !== "object")
    .slice(0, 8);

  return (
    <li className="border-b border-ink-800 px-5 py-4 last:border-b-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="font-display text-sm font-semibold text-ink-100">{title}</h3>
        {source && (
          <span className="rounded-full border border-ink-700 px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-400">
            {source}
          </span>
        )}
      </div>

      {snippet && <p className="mt-2 text-sm leading-relaxed text-ink-400">{snippet}</p>}

      {url && (
        <a
          href={url}
          target="_blank"
          rel="noreferrer"
          className="mt-2 inline-flex items-center gap-1.5 font-mono text-[11px] text-saffron-300 hover:text-saffron-200"
        >
          <ExternalLink className="h-3.5 w-3.5" />
          <span className="truncate">{url}</span>
        </a>
      )}

      {!snippet && fallback.length > 0 && (
        <dl className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 sm:grid-cols-2">
          {fallback.map(([k, v]) => (
            <div key={k} className="flex items-baseline gap-2">
              <dt className="shrink-0 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
                {k}
              </dt>
              <dd className="truncate text-xs text-ink-300" title={String(v)}>
                {String(v)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}

export default function OsintPage() {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<OsintResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const q = query.trim();
    if (!q) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await osintSearch(q, 10));
    } catch (err) {
      setResult(null);
      setError(err instanceof Error ? err.message : "OSINT search failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <header className="border-b border-ink-800 pb-4">
        <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
          Open-source collection
        </p>
        <h1 className="mt-1.5 flex items-center gap-2 font-display text-2xl font-bold text-ink-50">
          <Radar className="h-6 w-6 text-saffron-400" />
          OSINT search
        </h1>
        <p className="mt-2 flex items-center gap-2 text-sm text-ink-400">
          <Info className="h-4 w-4 text-ink-500" />
          The collector reads only public, open sources.
        </p>
      </header>

      <form onSubmit={handleSubmit} className="flex flex-col gap-3 border border-ink-800 bg-ink-900 p-4 sm:flex-row">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-600" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Query public sources — names, handles, locations, keywords…"
            className="w-full border border-ink-700 bg-ink-950 py-2.5 pl-9 pr-3 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
          />
        </div>
        <button
          type="submit"
          disabled={busy || !query.trim()}
          className="flex items-center justify-center gap-2 bg-saffron-400 px-6 py-2.5 font-mono text-xs font-semibold uppercase tracking-[0.14em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          Search
        </button>
      </form>

      {error && (
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      )}

      {result && !result.enabled && (
        <Panel title="Collector disabled">
          <p className="text-sm leading-relaxed text-ink-400">
            {result.notice ?? "The OSINT collector is disabled on this deployment."}
          </p>
        </Panel>
      )}

      {result && result.enabled && (
        <Panel
          title="Results"
          actions={
            <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
              {result.count} results · run {result.run_id.slice(0, 8)}
            </span>
          }
          bodyClassName="p-0"
        >
          {result.items.length === 0 ? (
            <div className="p-5">
              <EmptyState
                message={`No open-source records matched "${result.query}".`}
              />
            </div>
          ) : (
            <ul>
              {result.items.map((item, index) => (
                <OsintItemView key={index} item={item} />
              ))}
            </ul>
          )}
          {result.submission_id && (
            <div className="border-t border-ink-800 px-5 py-3">
              <Label>Logged as submission {result.submission_id}</Label>
            </div>
          )}
        </Panel>
      )}
    </div>
  );
}
