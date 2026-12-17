import type { ReactNode } from "react";

type Tone = "canvas" | "white" | "dark";

const surface: Record<Tone, string> = {
  canvas: "bg-canvas text-fg border-b border-line",
  white: "bg-surface text-fg border-b border-line",
  dark: "bg-ink-950 text-ink-50 border-b border-ink-800",
};

const eyebrowColor: Record<Tone, string> = {
  canvas: "text-saffron-600",
  white: "text-saffron-600",
  dark: "text-saffron-400",
};

const introColor: Record<Tone, string> = {
  canvas: "text-fg-muted",
  white: "text-fg-muted",
  dark: "text-ink-300",
};

type Props = {
  id: string;
  eyebrow: string;
  title: string;
  intro?: string;
  tone?: Tone;
  children: ReactNode;
};

export default function Section({ id, eyebrow, title, intro, tone = "white", children }: Props) {
  return (
    <section id={id} className={`${surface[tone]} py-20`}>
      <div className="mx-auto max-w-6xl px-6">
        <div className="grid gap-6 lg:grid-cols-12 lg:items-start">
          <div className="lg:col-span-6">
            <p className={`font-mono text-xs uppercase tracking-[0.2em] ${eyebrowColor[tone]}`}>
              {eyebrow}
            </p>
            <h2 className="mt-3 text-3xl font-bold leading-tight sm:text-4xl">{title}</h2>
          </div>
          {intro && (
            <p className={`text-base leading-relaxed lg:col-span-6 lg:pt-6 ${introColor[tone]}`}>
              {intro}
            </p>
          )}
        </div>
        <div className="mt-12">{children}</div>
      </div>
    </section>
  );
}