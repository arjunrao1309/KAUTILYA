import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ChevronRight, Loader2, MapPin, Search, ShieldAlert } from "lucide-react";
import { listDossiers, formatDateTime, type DossierSummary } from "@/lib/api";
import { EmptyState, Label, StatusPill } from "@/components/ui";

export default function DossiersPage() {
  const [items, setItems] = useState<DossierSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");

  useEffect(() => {
    let active = true;
    setLoading(true);
    listDossiers()
      .then((data) => {
        if (active) setItems(data.items ?? []);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load dossiers.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const statusOptions = useMemo(() => {
    const set = new Set<string>();
    for (const d of items) if (d.status) set.add(d.status);
    return ["all", ...Array.from(set).sort()];
  }, [items]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((d) => {
      if (status !== "all" && d.status !== status) return false;
      if (!q) return true;
      const haystack = [d.title, d.primary_category_label, ...(d.locations ?? [])]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [items, query, status]);

  return (
    <div className="space-y-6">
      <header className="border-b border-ink-800 pb-4">
        <p className="font-mono text-[10px] uppercase tracking-[0.24em] text-ink-500">
          Correlation output
        </p>
        <h1 className="mt-1.5 font-display text-2xl font-bold text-ink-50">Dossiers</h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-ink-400">
          Unified reports auto-assembled by the hidden correlation engine from many citizen
          reports. Each dossier is a living object — it evolves as new reports are ingested.
        </p>
      </header>

      <div className="flex flex-col gap-3 border border-ink-800 bg-ink-900 p-4 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-600" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search title, location, category…"
            className="w-full border border-ink-700 bg-ink-950 py-2.5 pl-9 pr-3 font-mono text-sm text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
          />
        </div>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="border border-ink-700 bg-ink-950 px-3 py-2.5 font-mono text-xs uppercase tracking-[0.14em] text-ink-200 focus:border-saffron-500 focus:outline-none"
        >
          {statusOptions.map((s) => (
            <option key={s} value={s}>
              {s === "all" ? "All statuses" : s}
            </option>
          ))}
        </select>
      </div>

      {loading && (
        <div className="flex items-center gap-3 py-16 text-ink-400">
          <Loader2 className="h-5 w-5 animate-spin text-saffron-400" />
          <span className="font-mono text-xs uppercase tracking-[0.16em]">
            Querying dossier store…
          </span>
        </div>
      )}

      {!loading && error && (
        <div className="flex items-start gap-2 border border-red-500/60 bg-red-500/10 px-3 py-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
          <p className="font-mono text-[11px] leading-relaxed text-red-300">{error}</p>
        </div>
      )}

      {!loading && !error && items.length === 0 && (
        <EmptyState
          message="No dossiers exist yet. Dossiers form automatically once enough citizen reports correlate around shared subjects, actors or locations."
        />
      )}

      {!loading && !error && items.length > 0 && filtered.length === 0 && (
        <EmptyState message="No dossiers match the current filters." />
      )}

      {!loading && !error && filtered.length > 0 && (
        <ul className="space-y-2">
          {filtered.map((d) => (
            <li key={d.id}>
              <Link
                to={`/dossiers/${d.id}`}
                className="block border border-ink-800 bg-ink-900 p-4 transition hover:border-ink-600"
              >
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate font-display text-base font-semibold text-ink-50">
                        {d.title}
                      </h2>
                      <StatusPill status={d.status} />
                      <span className="rounded-full border border-ink-700 px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-400">
                        v{d.version}
                      </span>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                      <Label className="text-saffron-400">
                        {d.primary_category_label ?? d.primary_category ?? "uncategorised"}
                      </Label>
                      <span className="text-ink-700">·</span>
                      <Label>{d.classification}</Label>
                      <span className="text-ink-700">·</span>
                      <Label>{d.submission_count} reports</Label>
                      <span className="text-ink-700">·</span>
                      <Label>{d.evidence_count} evidence</Label>
                    </div>

                    {(d.locations?.length ?? 0) > 0 && (
                      <div className="mt-2 flex flex-wrap items-center gap-1.5">
                        <MapPin className="h-3.5 w-3.5 text-ink-600" />
                        {d.locations.slice(0, 4).map((loc) => (
                          <span
                            key={loc}
                            className="border border-ink-800 px-2 py-0.5 font-mono text-[10px] text-ink-400"
                          >
                            {loc}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-col items-end gap-2">
                    <div className="text-right">
                      <p className="font-mono text-lg font-semibold text-saffron-400">
                        {Math.round((d.max_link_score ?? 0) * 100)}%
                      </p>
                      <p className="font-mono text-[9px] uppercase tracking-[0.14em] text-ink-500">
                        confidence
                      </p>
                    </div>
                    <p className="font-mono text-[10px] text-ink-500">
                      {formatDateTime(d.updated_at)}
                    </p>
                    <ChevronRight className="h-4 w-4 text-ink-600" />
                  </div>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
