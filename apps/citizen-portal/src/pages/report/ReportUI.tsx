import type { ReactNode } from "react";
import { FileText, FileAudio, FileVideo, FileImage, File as FileIcon, FileSpreadsheet } from "lucide-react";
import { formatBytes } from "@/lib/api";

const STATUS_TONE: Record<string, string> = {
  received: "border-ink-300 bg-ink-100 text-ink-700",
  processing: "border-saffron-300 bg-saffron-50 text-saffron-700",
  processed: "border-green-200 bg-green-50 text-green-800",
  failed: "border-red-200 bg-red-50 text-red-800",
};

const STATUS_LABEL: Record<string, string> = {
  received: "Received",
  processing: "Processing",
  processed: "Processed",
  failed: "Failed",
};

export function StatusBadge({ status }: { status: string }) {
  const tone = STATUS_TONE[status] ?? "border-line bg-canvas text-fg-muted";
  return (
    <span
      className={`inline-flex items-center border px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] ${tone}`}
    >
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}

const KIND_ICON = {
  image: FileImage,
  audio: FileAudio,
  video: FileVideo,
  document: FileSpreadsheet,
  text: FileText,
  other: FileIcon,
} as const;

export function KindIcon({ kind, className }: { kind: string; className?: string }) {
  const Icon = KIND_ICON[kind as keyof typeof KIND_ICON] ?? FileIcon;
  return <Icon className={className} />;
}

export function Panel({
  title,
  actions,
  children,
  className = "",
}: {
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`border border-line bg-surface ${className}`}>
      {title && (
        <header className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <h2 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-fg-muted">
            {title}
          </h2>
          {actions}
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function EvidenceList({
  evidence,
  urlFor,
}: {
  evidence: {
    id: string;
    kind: string;
    media_type: string;
    original_filename: string | null;
    size_bytes: number;
    sha256_prefix: string;
    caption: string | null;
  }[];
  urlFor?: (evidenceId: string) => string;
}) {
  if (evidence.length === 0) {
    return (
      <p className="text-sm text-fg-muted">
        No files were attached to this report.
      </p>
    );
  }

  return (
    <ul className="divide-y divide-line">
      {evidence.map((item) => (
        <li key={item.id} className="flex items-start gap-3 py-3 first:pt-0 last:pb-0">
          <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center border border-line bg-canvas text-fg-muted">
            <KindIcon kind={item.kind} className="h-4 w-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="truncate text-sm font-medium text-fg">
                {item.original_filename ?? "Untitled artefact"}
              </span>
              <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-fg-muted">
                {item.kind}
              </span>
            </div>
            <p className="mt-0.5 font-mono text-[11px] text-fg-muted">
              {formatBytes(item.size_bytes)} · sha256:{item.sha256_prefix}
            </p>
            {item.caption && (
              <p className="mt-1.5 border-l-2 border-saffron-400 pl-3 text-xs leading-relaxed text-fg-muted">
                {item.caption}
              </p>
            )}
          </div>
          {urlFor && (
            <a
              href={urlFor(item.id)}
              target="_blank"
              rel="noreferrer"
              className="shrink-0 border border-line px-3 py-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-fg-muted transition hover:border-ink-950 hover:text-ink-950"
            >
              Open
            </a>
          )}
        </li>
      ))}
    </ul>
  );
}
