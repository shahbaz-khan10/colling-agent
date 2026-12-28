import type { IconName } from "@/components/Icon";

export type NavGroup = "Overview" | "Calls" | "Sales" | "AI studio" | "Admin";

/** The order of the groups in the sidebar. */
export const NAV_GROUPS: NavGroup[] = ["Overview", "Calls", "Sales", "AI studio", "Admin"];

export interface NavItem {
  label: string;
  href: string;
  icon: IconName;
  group: NavGroup;
  /** Short description shown on the module's placeholder page. */
  description: string;
}

export const NAV_ITEMS: NavItem[] = [
  {
    label: "Dashboard",
    href: "/",
    icon: "home",
    group: "Overview",
    description: "Calls, leads and confirmed sales at a glance.",
  },
  {
    label: "AI Playground",
    href: "/playground",
    icon: "chat",
    group: "AI studio",
    description: "Talk to the AI brain directly to test its answers.",
  },
  {
    label: "Speech to Text",
    href: "/speech",
    icon: "mic",
    group: "AI studio",
    description: "Transcribe audio files with the local speech model.",
  },
  {
    label: "Text to Speech",
    href: "/voice",
    icon: "speaker",
    group: "AI studio",
    description: "Turn text or AI replies into speech with the local voice model.",
  },
  {
    label: "Live Conversation",
    href: "/conversation",
    icon: "waveform",
    group: "AI studio",
    description: "Talk to the AI sales agent by voice, in real time, with interruptions.",
  },
  {
    label: "AI Agents",
    href: "/agents",
    icon: "bot",
    group: "AI studio",
    description: "Configure AI sales agents: voice, language, persona and the products they sell.",
  },
  {
    label: "Products",
    href: "/products",
    icon: "box",
    group: "Sales",
    description: "The product catalogue, offers, stock and documents the agent answers from.",
  },
  {
    label: "Customer Targeting",
    href: "/targeting",
    icon: "compass",
    group: "Sales",
    description: "Which kinds of companies need each product, how to research them, and how well they fit.",
  },
  {
    label: "Customers",
    href: "/customers",
    icon: "users",
    group: "Sales",
    description: "Customer records, contact details and interaction history.",
  },
  {
    label: "Leads",
    href: "/leads",
    icon: "target",
    group: "Sales",
    description: "Possible sales, from first contact to the order.",
  },
  {
    label: "Follow-ups",
    href: "/follow-ups",
    icon: "clock",
    group: "Sales",
    description: "Planned contacts with customers, and what is overdue.",
  },
  {
    label: "Campaigns",
    href: "/campaigns",
    icon: "megaphone",
    group: "Calls",
    description: "Plan outbound calling campaigns, audiences and schedules.",
  },
  {
    label: "Call Workspace",
    href: "/live-calls",
    icon: "phone",
    group: "Calls",
    description: "Call a lead with the AI agent and follow the conversation live.",
  },
  {
    label: "Call History",
    href: "/call-history",
    icon: "history",
    group: "Calls",
    description: "Recordings, transcripts and outcomes of completed calls.",
  },
  {
    label: "Sales",
    href: "/sales",
    icon: "cart",
    group: "Sales",
    description: "Lead results, products and confirmed sales.",
  },
  {
    label: "Analytics",
    href: "/analytics",
    icon: "chart",
    group: "Overview",
    description: "Calls, the performance of the AI agent, and reports.",
  },
  {
    label: "Settings",
    href: "/settings",
    icon: "settings",
    group: "Admin",
    description: "Organization, team members and integration settings.",
  },
  {
    label: "System",
    href: "/system",
    icon: "shield",
    group: "Admin",
    description: "Health of the services, and planned modules.",
  },
];

/** Routes that have their own page (not the generic placeholder). */
const BUILT_ROUTES = new Set([
  "/", "/playground", "/speech", "/voice", "/conversation", "/products",
  "/customers", "/leads", "/follow-ups", "/call-history", "/settings",
  "/sales", "/analytics", "/system", "/live-calls", "/targeting", "/campaigns",
]);

/** Modules that are still placeholders for later phases. */
export const MODULE_ITEMS = NAV_ITEMS.filter((item) => !BUILT_ROUTES.has(item.href));

export function findModule(slug: string): NavItem | undefined {
  return MODULE_ITEMS.find((item) => item.href === `/${slug}`);
}
