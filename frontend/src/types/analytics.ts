import type { Lead } from "@/types/crm";

export interface Period {
  first_day: string;
  last_day: string;
  previous_from: string;
  previous_to: string;
  timezone: string;
  generated_at: string;
}

export interface Metric {
  value: number;
  /** null: there is no complete previous period to compare with */
  previous: number | null;
  change_percent: number | null;
}

export interface Money {
  currency: string;
  amount: number;
}

export interface Count {
  key: string;
  count: number;
}

export interface Overview {
  period: Period;
  metrics: Record<string, Metric>;
  confirmed_revenue: Money[];
}

export interface CallPoint {
  start: string;
  total: number;
  inbound: number;
  outbound: number;
  answered: number;
  missed: number;
  not_reached: number;
  failed: number;
  talk_seconds: number;
  average_seconds: number | null;
}

export interface CallAnalytics {
  period: Period;
  totals: CallPoint;
  trend: CallPoint[];
  outcomes: Count[];
  failure_reasons: Count[];
}

export interface SalesPoint {
  start: string;
  new_leads: number;
  qualified: number;
  converted: number;
  lost: number;
  confirmed_sales: number;
  revenue: Record<string, number>;
}

export interface ProductRow {
  product_id: string | null;
  name: string;
  interested_leads: number;
  confirmed_sales: number;
  revenue: Money[];
}

export interface SalesAnalytics {
  period: Period;
  new_leads: number;
  qualified: number;
  converted: number;
  lost: number;
  conversion_rate: number | null;
  purchase_intent: number;
  confirmed_sales: number;
  confirmed_revenue: Money[];
  outcomes: Count[];
  products: ProductRow[];
  trend: SalesPoint[];
}

export interface LeadAnalytics {
  period: Period;
  items: Lead[];
  total: number;
  by_status: Count[];
  by_source: Count[];
  average_score: number | null;
}

export interface Timing {
  count: number;
  average_ms: number | null;
  median_ms: number | null;
  p95_ms: number | null;
}

export interface AgentPoint {
  start: string;
  handled: number;
  successful: number;
  failed: number;
  silent: number;
  handoffs_requested: number;
  handoffs_completed: number;
  replies: number;
  interrupted: number;
  response_ms: number | null;
  stt_ms: number | null;
  ollama_ms: number | null;
  tts_ms: number | null;
}

export interface AgentAnalytics {
  period: Period;
  totals: AgentPoint;
  handoffs_failed: number;
  completion_rate: number | null;
  interruption_rate: number | null;
  response: Timing;
  stt: Timing;
  ollama: Timing;
  tts: Timing;
  errors: Count[];
  trend: AgentPoint[];
}

export interface FunnelStage {
  stage: string;
  count: number;
  percent_of_new: number | null;
  percent_of_previous: number | null;
}

export interface Funnel {
  period: Period;
  stages: FunnelStage[];
  lost: number;
}

export interface FilterChoices {
  products: { value: string; label: string }[];
  call_outcomes: { value: string; label: string }[];
}

export interface ReportPreview {
  period: Period;
  columns: string[];
  rows: (string | number | null)[][];
  total: number;
}
