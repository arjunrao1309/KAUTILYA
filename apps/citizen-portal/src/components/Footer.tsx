import { APP_NAME, ORG_FULL_NAME } from "@/utils/constants";

const footerColumns = [
  {
    heading: "Get Involved",
    links: [
      { label: "Submit a Report", href: "/register" },
      { label: "Citizen Login", href: "/login" },
      { label: "How Reporting Works", href: "#how-it-works" },
      { label: "Evidence Guidelines", href: "#how-it-works" },
      { label: "Track Submission Status", href: "/login" },
      { label: "Public Awareness Advisories", href: "#history" },
    ],
  },
  {
    heading: "About ATOIU",
    links: [
      { label: "Kautilya: An Overview", href: "#about" },
      { label: "Historical Security Record", href: "#history" },
      { label: "Citizen Intake Portal", href: "#about" },
      { label: "Intelligence Middleware", href: "#about" },
      { label: "Analyst Workstation", href: "#about" },
      { label: "Verification Standards", href: "#faq" },
    ],
  },
  {
    heading: "Help & Support",
    links: [
      { label: "Frequently Asked Questions", href: "#faq" },
      { label: "Emergency Helpline (112)", href: "tel:112" },
      { label: "Report Technical Issue", href: "#faq" },
      { label: "Public Grievance", href: "#faq" },
      { label: "Site Map", href: "#top" },
      { label: "Feedback", href: "#faq" },
    ],
  },
  {
    heading: "Policies & Compliance",
    links: [
      { label: "Terms & Conditions", href: "#faq" },
      { label: "Privacy & Data Protection", href: "#faq" },
      { label: "Chain-of-Custody Policy", href: "#about" },
      { label: "Identity Verification Policy", href: "#faq" },
      { label: "Accessibility Statement", href: "#top" },
      { label: "Security Disclosure", href: "#faq" },
    ],
  },
];

export default function Footer() {
  return (
    <footer className="border-t border-ink-800 bg-ink-950 text-ink-300">
      <div className="mx-auto max-w-6xl px-6 py-16">
        <div className="grid grid-cols-2 gap-10 md:grid-cols-4">
          {footerColumns.map((col) => (
            <div key={col.heading}>
              <h3 className="font-display text-sm font-bold tracking-wide text-white">
                {col.heading}
              </h3>
              <ul className="mt-4 space-y-2.5 text-sm text-ink-300">
                {col.links.map((link) => (
                  <li key={link.label}>
                    <a
                      href={link.href}
                      className="transition hover:text-saffron-400"
                    >
                      {link.label}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>

        <div className="mt-14 flex flex-col justify-between gap-8 border-t border-ink-800 pt-8 md:flex-row md:items-center">
          <div>
            <p className="font-display text-xl font-bold tracking-tight text-white">
              {APP_NAME}
            </p>
            <p className="mt-1.5 text-xs text-ink-400">{ORG_FULL_NAME}</p>
          </div>

          <div className="border-l-2 border-saffron-400 py-0.5 pl-4 text-xs leading-relaxed text-ink-300 md:ml-auto md:max-w-sm">
            For active threats or emergencies, do not wait for portal review — dial{" "}
            <span className="font-semibold text-white">112</span> (National Emergency Number) immediately.
          </div>
        </div>
      </div>

      <div className="border-t border-ink-900 bg-black/40 px-6 py-4">
        <div className="mx-auto max-w-6xl text-xs text-ink-500">
          © {new Date().getFullYear()} {APP_NAME} · {ORG_FULL_NAME}. All rights reserved.
        </div>
      </div>
    </footer>
  );
}