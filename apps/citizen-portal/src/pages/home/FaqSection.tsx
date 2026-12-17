import { Plus } from "lucide-react";
import Section from "@/components/Section";
import { faqs } from "@/pages/home/content";

export default function FaqSection() {
  return (
    <Section
      id="faq"
      eyebrow="Common Questions"
      title="Frequently asked questions"
      tone="white"
    >
      <div className="divide-y divide-line border-y border-line">
        {faqs.map((f) => (
          <details key={f.q} className="group py-6">
            <summary className="flex cursor-pointer list-none items-center justify-between gap-6 text-left font-display text-lg font-semibold text-ink-950 [&::-webkit-details-marker]:hidden">
              <span>{f.q}</span>
              <Plus
                className="h-5 w-5 shrink-0 text-ink-950 transition-transform duration-200 group-open:rotate-45"
                aria-hidden="true"
              />
            </summary>
            <p className="mt-3 max-w-3xl text-sm leading-relaxed text-fg-muted">{f.a}</p>
          </details>
        ))}
      </div>
    </Section>
  );
}