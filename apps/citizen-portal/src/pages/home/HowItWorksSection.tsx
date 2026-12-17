import Section from "@/components/Section";
import { steps } from "@/pages/home/content";

export default function HowItWorksSection() {
  return (
    <Section
      id="how-it-works"
      eyebrow="Reporting Process"
      title="How to register and report"
      intro="Five steps from creating an account to tracking your submission."
      tone="canvas"
    >
      <ol className="grid gap-px border border-line bg-line sm:grid-cols-2 lg:grid-cols-5">
        {steps.map((s, i) => (
          <li key={s.title} className="bg-surface p-6">
            <p className="font-mono text-xs font-medium text-saffron-600">
              {String(i + 1).padStart(2, "0")}
            </p>
            <h3 className="mt-4 text-base font-bold text-ink-950">{s.title}</h3>
            <p className="mt-2 text-sm leading-relaxed text-fg-muted">{s.text}</p>
          </li>
        ))}
      </ol>

      <div className="mt-10 flex flex-wrap gap-3">
        <a
          href="/register"
          className="bg-ink-950 px-6 py-3 text-sm font-medium text-white transition hover:bg-ink-800"
        >
          Create an account
        </a>
        <a
          href="/login"
          className="border border-line bg-surface px-6 py-3 text-sm font-medium text-ink-950 transition hover:border-ink-950"
        >
          I already have an account
        </a>
      </div>
    </Section>
  );
}