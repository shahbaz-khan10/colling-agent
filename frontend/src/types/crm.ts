export type Role = "owner" | "admin" | "member";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  last_login_at: string | null;
}

export type Colleague = Pick<User, "id" | "full_name" | "role">;

export interface Page<T> {
  items: T[];
  total: number;
}

export interface CustomerRef {
  id: string;
  full_name: string | null;
  phone_number: string | null;
  company: string | null;
}

export interface Customer extends CustomerRef {
  email: string | null;
  notes: string | null;
  source: string | null;
  assigned_to: string | null;
  last_interaction_at: string | null;
  created_at: string;
  updated_at: string;
  do_not_call: boolean;
}

export const LEAD_STATUSES = ["new", "contacted", "interested", "qualified", "follow_up", "converted", "lost"] as const;
export type LeadStatus = (typeof LEAD_STATUSES)[number];

export interface Requirement {
  text: string;
  kind: string;
  source: "call" | "user";
  replaced: boolean;
}

export interface Lead {
  id: string;
  customer: CustomerRef;
  status: LeadStatus;
  assessment: string;
  score: number;
  source: string | null;
  product_id: string | null;
  product_name: string | null;
  requirements: Requirement[];
  objections: { type: string; quote: string; last_at: string }[];
  budget_amount: string | null;
  budget_currency: string | null;
  timeline: string | null;
  buying_intent: string | null;
  assigned_to: string | null;
  wants_person: boolean;
  last_activity_at: string | null;
  created_at: string;
}

export interface LeadDetail extends Lead {
  score_factors: { key: string; points: number; max: number; reason: string; evidence?: { quote: string }[] }[];
  summary: string | null;
  orders: string[];
}

export interface Call {
  id: string;
  customer: CustomerRef | null;
  lead_id: string | null;
  phone_number: string;
  direction: "inbound" | "outbound";
  status: string;
  outcome: string | null;
  started_at: string;
  ended_at: string | null;
  duration_s: number | null;
  summary: string | null;
  handoff_status: string;
  handoff_reason: string | null;
}

export interface CallReview {
  score: number;
  checks: Record<string, boolean>;
  weak_replies: { text: string; reasons: string[] }[];
  need: string[];
  budget: string | null;
  objections: string[];
  outcome: string | null;
  next_step: string | null;
}

export interface CallDetail extends Call {
  review?: CallReview | null;
  transcript: { role: "customer" | "agent"; text: string; at: string }[];
}

/** How the agent answers each objection, and what it offers as the next step. */
export interface Playbook {
  objections: { objection: string; reply: string }[];
  after_no: string;
  next_step: string;
}

/** Statuses of a call that is still going on. */
export const ACTIVE_CALL_STATUSES = ["queued", "dialing", "ringing", "in_progress", "on_hold", "transferring", "transferred"];

export type FollowUpStatus = "pending" | "completed" | "cancelled";
export const FOLLOW_UP_KINDS = ["call", "email", "meeting", "other"] as const;

export interface FollowUp {
  id: string;
  customer: CustomerRef;
  lead_id: string | null;
  kind: (typeof FOLLOW_UP_KINDS)[number];
  status: FollowUpStatus;
  due_at: string;
  overdue: boolean;
  notes: string | null;
  assigned_to: string | null;
  automatic: boolean;
  closed_at: string | null;
  created_at: string;
}

export interface Reminders {
  overdue: number;
  due_soon: number;
  items: FollowUp[];
}

export interface Activity {
  id: string;
  kind: string;
  text: string;
  data: Record<string, unknown>;
  lead_id: string | null;
  call_id: string | null;
  follow_up_id: string | null;
  actor_id: string | null;
  occurred_at: string;
}
