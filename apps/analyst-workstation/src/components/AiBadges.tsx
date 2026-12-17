import { Cpu, Sparkles, Workflow } from "lucide-react";
import type { AiTrace } from "@/lib/api";

/**
 * AI provenance badge. Makes the single most important distinction in the whole
 * workstation unmistakable: a real model call versus the deterministic rule
 * engine. When a model answered, it also shows exactly which one, the prompt
 * version, the latency and the token usage.
 */
export function AiTraceBadge({
  trace,
  generatedBy,
  className = "",
}: {
  trace?: AiTrace | null;
  generatedBy?: string;
  className?: string;
}) {
  const fallback = trace ? trace.is_fallback : generatedBy === "offline";
  const tone = fallback
    ? "border-ink-600 bg-ink-800 text-ink-300"
    : "border-saffron-500/60 bg-saffron-500/10 text-saffron-300";
  const Icon = fallback ? Workflow : Sparkles;
  const label = fallback ? "Rule engine · offline" : "LLM";

  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 ${className}`}>
      <span
        className={`inline-flex items-center gap-1.5 border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] ${tone}`}
        title={
          fallback
            ? trace?.fallback_reason ?? "Deterministic output — no model was called."
            : "This text was produced by a live language model."
        }
      >
        <Icon className="h-3 w-3" />
        {label}
      </span>
      {trace && (
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[10px] text-ink-500">
          <span className="text-ink-400">{trace.provider}</span>
          <span className="text-ink-700">·</span>
          <span>{trace.model_id}</span>
          <span className="text-ink-700">·</span>
          <span>prompt {trace.prompt_version}</span>
          {!fallback && (
            <>
              <span className="text-ink-700">·</span>
              <span className="inline-flex items-center gap-1">
                <Cpu className="h-3 w-3" />
                {trace.latency_ms} ms
              </span>
              {(trace.prompt_tokens != null || trace.completion_tokens != null) && (
                <>
                  <span className="text-ink-700">·</span>
                  <span>
                    {trace.prompt_tokens ?? 0}→{trace.completion_tokens ?? 0} tok
                  </span>
                </>
              )}
            </>
          )}
        </span>
      )}
    </div>
  );
}

export function CitationChips({ tokens }: { tokens?: string[] }) {
  if (!tokens || tokens.length === 0) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-1.5">
      {tokens.map((token, index) => (
        <span
          key={`${token}-${index}`}
          className="border border-saffron-600/40 bg-ink-950 px-2 py-0.5 font-mono text-[10px] text-saffron-300"
        >
          {token}
        </span>
      ))}
    </div>
  );
}

/** A compact, colour-coded chip for provider inventory rows. */
export function ProviderChip({
  name,
  configured,
  kind,
  textModel,
}: {
  name: string;
  configured: boolean;
  kind: string;
  textModel?: string | null;
}) {
  return (
    <span
      title={`${kind}${textModel ? ` · ${textModel}` : ""}`}
      className={`inline-flex items-center gap-1.5 border px-2 py-0.5 font-mono text-[10px] uppercase tracking-[0.12em] ${
        configured
          ? "border-green-500/50 bg-green-500/10 text-green-300"
          : "border-ink-700 bg-ink-950 text-ink-500"
      }`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${configured ? "bg-green-400" : "bg-ink-600"}`} />
      {name}
    </span>
  );
}
