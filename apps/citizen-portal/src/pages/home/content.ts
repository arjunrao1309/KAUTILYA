import { Cpu, FileText, Inbox, Monitor, Paperclip, Send, ShieldCheck, UserPlus } from "lucide-react";

export const historyIntro =
  "India has faced organised political violence in several forms since independence, from insurgencies and separatist movements to cross-border attacks and urban bombings. The milestones below are a brief, non-exhaustive record of events that shaped how the country approaches security and intelligence.";

export const timeline = [
  {
    year: "1967",
    title: "The Naxalbari uprising",
    text: "A peasant uprising in West Bengal gives rise to the Naxalite movement, the start of decades of Left-wing extremism across central and eastern India.",
  },
  {
    year: "1980s",
    title: "Militancy in Punjab",
    text: "Militancy in Punjab peaks through the 1980s and early 1990s, including the 1985 bombing of Air India Flight 182, which killed 329 people.",
  },
  {
    year: "1989",
    title: "Insurgency in Jammu & Kashmir",
    text: "An armed insurgency emerges in the Kashmir Valley and continues in varying forms for decades.",
  },
  {
    year: "1991",
    title: "Assassination of Rajiv Gandhi",
    text: "Former Prime Minister Rajiv Gandhi is killed by a suicide bomber at Sriperumbudur, Tamil Nadu, on 21 May.",
  },
  {
    year: "1993",
    title: "Mumbai serial bombings",
    text: "Coordinated blasts across Mumbai on 12 March kill more than 250 people.",
  },
  {
    year: "1999",
    title: "Hijacking of IC 814",
    text: "An Indian Airlines flight from Kathmandu to Delhi is hijacked on 24 December and flown to Kandahar.",
  },
  {
    year: "2001",
    title: "Attack on Parliament",
    text: "Gunmen attack the Parliament complex in New Delhi on 13 December.",
  },
  {
    year: "2008",
    title: "The Mumbai attacks",
    text: "Coordinated attacks across Mumbai from 26 to 29 November kill more than 160 people and lead to the creation of the National Investigation Agency.",
  },
  {
    year: "2019",
    title: "Pulwama attack",
    text: "A suicide car bombing on 14 February kills 40 CRPF personnel in Jammu & Kashmir.",
  },
  {
    year: "2025",
    title: "Pahalgam attack",
    text: "On 22 April, gunmen kill 26 civilians at the Baisaran meadow near Pahalgam, Jammu & Kashmir.",
  },
];

export const aboutIntro =
  "KAUTILYA is the citizen reporting and public information portal of ATOIU (Arjuna's Anti-Terrorism Open Intelligence Unit). Named after the ancient Indian treatise on statecraft, the portal provides a structured, accountable channel for citizens to report security-related observations and submit supporting evidence.";

export const platformParts = [
  {
    icon: Inbox,
    name: "Structured Citizen Intake",
    status: "Public Channel",
    text: "A guided reporting interface allowing verified citizens to document observations, locations, timelines, and contextual details in a standardized format.",
  },
  {
    icon: Cpu,
    name: "Evidence Integrity & Custody",
    status: "Chain of Custody",
    text: "Supporting photographs, documents, audio, and video files are preserved in their original unaltered form and linked directly to your submission record.",
  },
  {
    icon: Monitor,
    name: "Human-Led Verification",
    status: "Analyst Review",
    text: "Every submission is logged under a unique reference number and reviewed by authorized personnel to ensure accuracy, accountability, and responsible handling.",
  },
];

export const steps = [
  {
    icon: UserPlus,
    title: "Create an account",
    text: "Register with an email address and a strong password.",
  },
  {
    icon: ShieldCheck,
    title: "Verify your identity",
    text: "Complete identity verification to ensure every submitted report remains accountable.",
  },
  {
    icon: FileText,
    title: "Write your report",
    text: "Describe what you saw or know: what happened, where, when, and who was involved.",
  },
  {
    icon: Paperclip,
    title: "Attach evidence",
    text: "Add photos, video, audio, or documents. Originals are preserved exactly as uploaded.",
  },
  {
    icon: Send,
    title: "Submit and track",
    text: "Receive a reference number and follow the status of your submission from your dashboard.",
  },
];

export const faqs = [
  {
    q: "Who can submit a report?",
    a: "Any registered user who has completed identity verification.",
  },
  {
    q: "Why is identity verification required?",
    a: "Verified sources make reports accountable and help reviewers assess credibility while discouraging false or malicious submissions.",
  },
  {
    q: "What can I attach as evidence?",
    a: "Photographs, video, audio recordings, and documents. Original files are stored unaltered and referenced directly from your report.",
  },
  {
    q: "What happens after I submit?",
    a: "You receive a unique reference number. Your report is logged with its attached evidence and queued for review, and you can follow its status from your dashboard.",
  },
  {
    q: "Is my information protected?",
    a: "Submitted files are isolated from public access and handled under strict access controls limited to authorized review personnel.",
  },
  {
    q: "Is this an emergency service?",
    a: "No. If someone is in immediate danger, call 112, India's emergency number, or contact your local police.",
  },
];