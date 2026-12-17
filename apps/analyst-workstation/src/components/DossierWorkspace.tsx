import { useState, type FormEvent } from "react";
import {
  Activity,
  Check,
  Clock,
  FileText,
  History,
  Loader2,
  NotebookPen,
  Send,
  UserCheck,
} from "lucide-react";
import {
  addDossierNote,
  formatDateTime,
  type DossierWorkspace as Workspace,
  type TimelineEntry,
  type WorkspaceDecision,
} from "@/lib/api";
import { EmptyState, Label, Panel, StatusPill } from "@/components/ui";

// ---- Timeline (four clocks) ------------------------------------------------
// An event that happens, a source that publishes it, a citizen who submits it
// and the system that processes it are four different moments. Collapsing them
// into one "date" is how analysis goes wrong, so all four are shown side by side.
function ClockCell({
  label,
  value,
  tone = "text-ink-300",
}: {
  label: string;
  value: string | null;
  tone?: string;
}) {
  return (
    <div className="flex flex-col gap-0.5">
      <Label className="text-ink-600">{label}</Label>
      <span className={`font-mono text-[11px] ${value ? tone : "text-ink-600"}`}>
        {value ? formatDateTime(value) : "—"}
      </span>
    </div>
  );
}

function TimelineRow({ entry }: { entry: TimelineEntry }) {
  return (
    <li className="px-5 py-4">
      <div className="flex flex-wrap items-center gap-3">
        {entry.reference_code && (
          <span className="font-mono text-xs text-saffron-300">{entry.reference_code}</span>
        )}
        <span className="text-sm text-ink-100">{entry.title ?? "Untitled report"}</span>
        <StatusPill status={entry.status} />
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
        {entry.category_label && <Label className="text-saffron-400">{entry.category_label}</Label>}
        {entry.location && <Label>{entry.location}</Label>}
      </div>
      <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4">
        <ClockCell label="Event reported" value={entry.event_reported_at} tone="text-saffron-300" />
        <ClockCell label="Source published" value={entry.source_published_at} />
        <ClockCell label="Submitted" value={entry.submitted_at} />
        <ClockCell label="Processed" value={entry.processed_at} tone="text-green-300" />
      </div>
    </li>
  );
}

// ---- Notes -----------------------------------------------------------------
function Notes({ dossierId, notes, onAdded }: {
  dossierId: string;
  notes: Workspace["notes"];
  onAdded: () => void;
}) {
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = body.trim();
    if (text.length < 1 || busy) return;
    setBusy(true);
    setError(null);
    try {
      await addDossierNote(dossierId, text);
      setBody("");
      onAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save note.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="px-5 py-4">
      {notes.length === 0 ? (
        <p className="text-sm text-ink-500">No analyst notes recorded yet.</p>
      ) : (
        <ul className="space-y-2.5">
          {notes.map((note) => (
            <li key={note.id} className="border border-ink-800 bg-ink-950 px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-mono text-[10px] uppercase tracking-[0.12em] text-saffron-300">
                  {note.author_name ?? "analyst"}
                </span>
                <span className="text-ink-700">·</span>
                <span className="font-mono text-[10px] text-ink-500">
                  {formatDateTime(note.created_at)}
                </span>
              </div>
              <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
                {note.body}
              </p>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={submit} className="mt-3 flex items-start gap-2">
        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          rows={2}
          placeholder="Record an analyst note on this dossier…"
          className="flex-1 border border-ink-700 bg-ink-950 px-3 py-2 font-mono text-xs text-ink-100 placeholder:text-ink-600 focus:border-saffron-500 focus:outline-none"
        />
        <button
          type="submit"
          disabled={busy || !body.trim()}
          className="flex items-center gap-1.5 bg-saffron-400 px-3 py-2 font-mono text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-950 transition hover:bg-saffron-300 disabled:opacity-60"
        >
          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          Add
        </button>
      </form>
      {error && <p className="mt-1.5 font-mono text-[11px] text-red-400">{error}</p>}
    </div>
  );
}

// ---- Main ------------------------------------------------------------------
export default function DossierWorkspace({
  workspace,
  onNoteAdded,
}: {
  workspace: Workspace;
  onNoteAdded?: () => void;
}) {
  const timeline = [...workspace.timeline].sort((a, b) => {
    const ta = a.event_reported_at ? new Date(a.event_reported_at).getTime() : Infinity;
    const tb = b.event_reported_at ? new Date(b.event_reported_at).getTime() : Infinity;
    return ta - tb;
  });
  const counts = workspace.counts ?? {};

  return (
    <Panel
      title="Dossier workspace"
      actions={
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500">
          <span>{counts.notes ?? workspace.notes.length} notes</span>
          <span className="text-ink-700">·</span>
          <span>{counts.decisions ?? workspace.decisions.length} decisions</span>
          <span className="text-ink-700">·</span>
          <span>{counts.activity ?? workspace.activity.length} events</span>
        </span>
      }
      bodyClassName="p-0"
    >
      {/* Timeline — four clocks */}
      <section className="border-b border-ink-800">
        <header className="flex items-center gap-2 px-5 py-3">
          <Clock className="h-4 w-4 text-saffron-400" />
          <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
            Timeline · event / publication / submission / processing
          </h3>
        </header>
        {timeline.length === 0 ? (
          <div className="px-5 pb-4">
            <EmptyState icon={Clock} message="No timeline events are available." />
          </div>
        ) : (
          <ul className="divide-y divide-ink-800 border-t border-ink-800">
            {timeline.map((entry) => (
              <TimelineRow key={entry.submission_id} entry={entry} />
            ))}
          </ul>
        )}
      </section>

      <div className="grid gap-0 lg:grid-cols-2">
        {/* Analyst notes */}
        <section className="border-b border-ink-800 lg:border-b-0 lg:border-r">
          <header className="flex items-center gap-2 px-5 py-3">
            <NotebookPen className="h-4 w-4 text-saffron-400" />
            <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
              Analyst notes
            </h3>
          </header>
          <div className="border-t border-ink-800">
            <Notes dossierId={workspace.dossier_id} notes={workspace.notes} onAdded={() => onNoteAdded?.()} />
          </div>
        </section>

        {/* Human decisions */}
        <section>
          <header className="flex items-center gap-2 px-5 py-3">
            <UserCheck className="h-4 w-4 text-saffron-400" />
            <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
              Human decisions
            </h3>
          </header>
          <div className="border-t border-ink-800 px-5 py-4">
            {workspace.decisions.length === 0 ? (
              <p className="text-sm text-ink-500">No human decisions recorded for this dossier.</p>
            ) : (
              <ul className="space-y-3">
                {workspace.decisions.map((decision: WorkspaceDecision) => (
                  <li key={decision.id} className="border border-ink-800 bg-ink-950 px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="inline-flex items-center gap-1 font-mono text-[10px] uppercase tracking-[0.12em] text-green-300">
                        <Check className="h-3 w-3" />
                        {decision.action}
                      </span>
                      <span className="text-ink-700">·</span>
                      <span className="font-mono text-[10px] text-ink-500">
                        {decision.actor_name ?? "analyst"} · {formatDateTime(decision.created_at)}
                      </span>
                    </div>
                    <p className="mt-1.5 text-sm leading-relaxed text-ink-200">{decision.rationale}</p>
                    <Label className="mt-1 block text-ink-600">
                      {decision.target_type} {decision.target_id.slice(0, 8)}
                    </Label>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      {/* Provenance + activity */}
      <div className="grid gap-0 border-t border-ink-800 lg:grid-cols-2">
        <section className="border-b border-ink-800 lg:border-b-0 lg:border-r">
          <header className="flex items-center gap-2 px-5 py-3">
            <FileText className="h-4 w-4 text-ink-500" />
            <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
              Provenance ({workspace.provenance.length})
            </h3>
          </header>
          <div className="border-t border-ink-800 px-5 py-4">
            {workspace.provenance.length === 0 ? (
              <p className="text-sm text-ink-500">No source records traced for this dossier.</p>
            ) : (
              <ul className="space-y-1.5">
                {workspace.provenance.map((link) => (
                  <li key={`${link.kind}-${link.id}`} className="flex items-center gap-2">
                    <Label className="text-ink-500">{link.kind}</Label>
                    <span className="truncate text-sm text-ink-200">{link.label}</span>
                    {link.reference_code && (
                      <span className="ml-auto shrink-0 font-mono text-[10px] text-saffron-300">
                        {link.reference_code}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <section>
          <header className="flex items-center gap-2 px-5 py-3">
            <History className="h-4 w-4 text-ink-500" />
            <h3 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-300">
              Activity history
            </h3>
          </header>
          <div className="border-t border-ink-800 px-5 py-4">
            {workspace.activity.length === 0 ? (
              <p className="text-sm text-ink-500">No recorded activity for this dossier.</p>
            ) : (
              <ul className="space-y-2">
                {workspace.activity.map((event) => (
                  <li key={event.seq} className="flex items-start gap-2.5">
                    <Activity className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-600" />
                    <div className="min-w-0">
                      <p className="font-mono text-[11px] text-ink-200">{event.action}</p>
                      <p className="mt-0.5 font-mono text-[10px] text-ink-500">
                        {event.actor_service ?? "system"} · {formatDateTime(event.occurred_at)}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>
    </Panel>
  );
}
