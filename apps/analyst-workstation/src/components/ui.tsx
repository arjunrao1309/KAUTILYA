import type { ComponentType, ReactNode } from "react";
import {
  File,
  FileAudio,
  FileImage,
  FileSpreadsheet,
  FileText,
  FileVideo,
  Files,
} from "lucide-react";

// ---- Panel -----------------------------------------------------------------
export function Panel({
  title,
  actions,
  children,
  className = "",
  bodyClassName = "p-5",
  id,
}: {
  title?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  id?: string;
}) {
  return (
    <section id={id} className={`border border-ink-800 bg-ink-900 ${className}`}>
      {title && (
        <header className="flex items-center justify-between gap-4 border-b border-ink-800 px-5 py-3">
          <h2 className="font-mono text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-400">
            {title}
          </h2>
          {actions}
        </header>
      )}
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

// ---- StatusPill ------------------------------------------------------------
const STATUS_TONE: Record<string, string> = {
  open: "border-saffron-500/60 bg-saffron-500/10 text-saffron-300",
  review: "border-sky-500/60 bg-sky-500/10 text-sky-300",
  closed: "border-ink-600 bg-ink-800 text-ink-300",
  received: "border-ink-600 bg-ink-800 text-ink-300",
  processing: "border-saffron-500/60 bg-saffron-500/10 text-saffron-300",
  processed: "border-green-500/60 bg-green-500/10 text-green-300",
  failed: "border-red-500/60 bg-red-500/10 text-red-300",
  proposed: "border-sky-500/60 bg-sky-500/10 text-sky-300",
  pending: "border-sky-500/60 bg-sky-500/10 text-sky-300",
  machine_matched: "border-saffron-500/60 bg-saffron-500/10 text-saffron-300",
  accepted: "border-green-500/60 bg-green-500/10 text-green-300",
  rejected: "border-red-500/60 bg-red-500/10 text-red-300",
};

export function StatusPill({ status, className = "" }: { status: string; className?: string }) {
  const tone = STATUS_TONE[status] ?? "border-ink-600 bg-ink-800 text-ink-300";
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] ${tone} ${className}`}
    >
      {status || "unknown"}
    </span>
  );
}

// ---- Stat ------------------------------------------------------------------
export function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="border border-ink-800 bg-ink-900 p-4">
      <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-ink-500">{label}</p>
      <p className="mt-2 font-display text-3xl font-bold text-saffron-400">{value}</p>
    </div>
  );
}

// ---- EmptyState ------------------------------------------------------------
export function EmptyState({
  message,
  icon: Icon = Files,
}: {
  message: string;
  icon?: ComponentType<{ className?: string }>;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 border border-dashed border-ink-800 px-6 py-10 text-center">
      <Icon className="h-6 w-6 text-ink-600" />
      <p className="max-w-md text-sm leading-relaxed text-ink-400">{message}</p>
    </div>
  );
}

// ---- KindIcon --------------------------------------------------------------
const KIND_ICON: Record<string, ComponentType<{ className?: string }>> = {
  image: FileImage,
  audio: FileAudio,
  video: FileVideo,
  document: FileSpreadsheet,
  text: FileText,
  other: File,
};

export function KindIcon({ kind, className }: { kind: string; className?: string }) {
  const Icon = KIND_ICON[kind] ?? File;
  return <Icon className={className} />;
}

// ---- Small label helper ----------------------------------------------------
export function Label({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={`font-mono text-[10px] uppercase tracking-[0.14em] text-ink-500 ${className}`}
    >
      {children}
    </span>
  );
}
