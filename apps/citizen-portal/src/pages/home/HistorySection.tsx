import Section from "@/components/Section";
import { historyIntro, timeline } from "@/pages/home/content";

export default function HistorySection() {
  return (
    <Section
      id="history"
      eyebrow="Historical Context"
      title="A brief history of terrorism in India"
      intro={historyIntro}
      tone="dark"
    >
      <div className="divide-y divide-ink-800 border-y border-ink-800">
        {timeline.map((e) => (
          <article
            key={e.year}
            className="grid gap-3 py-6 sm:grid-cols-12 sm:items-baseline"
          >
            <p className="font-mono text-sm font-medium text-saffron-400 sm:col-span-2">
              {e.year}
            </p>
            <h3 className="text-lg font-semibold text-white sm:col-span-4">{e.title}</h3>
            <p className="text-sm leading-relaxed text-ink-300 sm:col-span-6">{e.text}</p>
          </article>
        ))}
      </div>
      <p className="mt-6 text-xs text-ink-400">
        Figures reflect widely reported public-record estimates and may vary across official archives.
      </p>
    </Section>
  );
}