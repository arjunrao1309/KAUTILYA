import Section from "@/components/Section";
import { aboutIntro, platformParts } from "@/pages/home/content";

export default function AboutSection() {
  return (
    <Section
      id="about"
      eyebrow="Platform Overview"
      title="What is KAUTILYA?"
      intro={aboutIntro}
      tone="white"
    >
      <div className="grid gap-px border border-line bg-line md:grid-cols-3">
        {platformParts.map((p) => (
          <article key={p.name} className="flex flex-col justify-between bg-surface p-8">
            <div>
              <p className="font-mono text-xs uppercase tracking-wider text-saffron-600">
                {p.status}
              </p>
              <h3 className="mt-3 text-xl font-bold text-ink-950">{p.name}</h3>
              <p className="mt-3 text-sm leading-relaxed text-fg-muted">{p.text}</p>
            </div>
          </article>
        ))}
      </div>

      <blockquote className="mt-12 border-l-4 border-ink-950 bg-canvas p-6 font-display text-lg font-medium text-ink-950">
        Every submitted report and supporting file remains preserved in its original form and subject to human review.
      </blockquote>
    </Section>
  );
}