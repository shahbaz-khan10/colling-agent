import type { IconName } from "@/components/Icon";

export interface NavItem {
  label: string;
  href: string;
  icon: IconName;
  /** Short description shown on the module's placeholder page. */
  description: string;
}

export const NAV_ITEMS: NavItem[] = [
  {
    label: "Dashboard",
    href: "/",
    icon: "home",
    description: "Calls, leads and confirmed sales at a glance.",
  },
  {
    label: "AI Playground",
    href: "/playground",
    icon: "chat",
    description: "Talk to the AI brain directly to test its answers.",
  },
  {
    label: "Speech to Text",
    href: "/speech",
    icon: "mic",
    description: "Transcribe audio files with the local speech model.",
  },
  {
    label: "Text to Speech",
    href: "/voice",
    icon: "speaker",
    description: "Turn text or AI replies into speech with the local voice model.",
  },
  {
    label: "Live Conversation",
    href: "/conversation",
    icon: "waveform",
    description: "Talk to the AI sales agent by voice, in real time, with interruptions.",
  },
  {
    label: "AI Agents",
    href: "/agents",
    icon: "bot",
    description: "Configure AI sales agents: voice, language, persona and the products they sell.",
  },
  {
    label: "Products",
    href: "/products",
    icon: "box",
    description: "The product catalogue, offers, stock and documents the agent answers from.",
  },
  {
    label: "Customers",
    href: "/customers",
    icon: "users",
    description: "Customer records, contact details and interaction history.",
  },
  {
    label: "Leads",
    href: "/leads",
    icon: "chart",
    description: "Possible sales, from first contact to the order.",
  },
  {
    label: "Follow-ups",
    href: "/follow-ups",
    icon: "clock",
    description: "Planned contacts with customers, and what is overdue.",
  },
  {
    label: "Campaigns",
    href: "/campaigns",
    icon: "megaphone",
    description: "Plan outbound calling campaigns, audiences and schedules.",
  },
  {
    label: "Live Calls",
    href: "/live-calls",
    icon: "phone",
    description: "Monitor calls that are in progress.",
  },
  {
    label: "Call History",
    href: "/call-history",
    icon: "phone",
    description: "Recordings, transcripts and outcomes of completed calls.",
  },
  {
    label: "Sales",
    href: "/sales",
    icon: "cart",
    description: "Lead results, products and confirmed sales.",
  },
  {
    label: "Analytics",
    href: "/analytics",
    icon: "chart",
    description: "Calls, the performance of the AI agent, and reports.",
  },
  {
    label: "Settings",
    href: "/settings",
    icon: "settings",
    description: "Organization, team members and integration settings.",
  },
  {
    label: "System",
    href: "/system",
    icon: "shield",
    description: "Health of the services, and planned modules.",
  },
];

/** Routes that have their own page (not the generic placeholder). */
const BUILT_ROUTES = new Set([
  "/", "/playground", "/speech", "/voice", "/conversation", "/products",
  "/customers", "/leads", "/follow-ups", "/call-history", "/settings",
  "/sales", "/analytics", "/system",
]);

/** Modules that are still placeholders for later phases. */
export const MODULE_ITEMS = NAV_ITEMS.filter((item) => !BUILT_ROUTES.has(item.href));

export function findModule(slug: string): NavItem | undefined {
  return MODULE_ITEMS.find((item) => item.href === `/${slug}`);
}
