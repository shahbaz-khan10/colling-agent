export type Basis = "seller" | "catalogue" | "ai_assumption" | "rule_assumption" | "verified_external";

export interface Finding {
  value: string;
  reason: string;
  basis: Basis;
}

export interface Market {
  target_market: string[];
  problems_solved: string[];
  competitors: string[];
  unique_benefits: string[];
  packages: { name: string; price: string; description: string }[];
}

export interface ProductOverview {
  id: string;
  name: string;
  category: string | null;
  completeness: number;
  missing: { field: string; why: string }[];
  market: Market;
  reports: number;
}

export interface Factor {
  points: number;
  max: number;
  reason: string;
}

export interface Evidence {
  finding: string;
  source_url: string | null;
  observed_on: string | null;
}

export interface Prospect {
  id: string;
  company_name: string;
  industry: string | null;
  country: string | null;
  city: string | null;
  company_size: string | null;
  website: string | null;
  description: string | null;
  evidence: Evidence[];
  contact_channel: string | null;
  contact_value: string | null;
  contact_source_url: string | null;
  score: number;
  grade: string;
  breakdown: Record<string, Factor>;
  do_not_call: boolean;
  outreach_status: string;
  source?: string;
  verification?: Verification;
  created_at: string;
}

export interface Verification {
  checked_at?: string;
  reachable?: boolean;
  status?: number;
  final_url?: string;
  title?: string | null;
  allowed_by_robots?: boolean;
  error?: string;
}

export interface Suggestion {
  query: string;
  strategy: string;
  strategy_name: string;
  industries: string[];
  note: string;
}

export interface DiscoverResult {
  found: number;
  added: number;
  skipped_duplicates: number;
  source: string;
  prospects: Prospect[];
}

export interface Strategy {
  industries_to_search: string[];
  keywords: string[];
  example_searches: string[];
  sources: { name: string; use: string; rules: string }[];
  information_to_collect: string[];
  never_collect: string[];
  evidence_of_need: string[];
  compliance: string[];
}

export interface ReportContent {
  product: {
    name: string;
    category: string | null;
    description: string | null;
    features: string[];
    price: string | null;
    packages: { name: string; price: string; description: string }[];
    missing: { field: string; why: string }[];
    completeness: number;
  };
  profile: Record<string, Finding[]>;
  fit_summary: Finding | null;
  strategy: Strategy;
  scoring_criteria: { factor: string; max: number; how: string }[];
  unverified_findings: number;
}

export interface ReportSummary {
  id: string;
  product_id: string;
  product_name: string;
  country: string;
  industries: string[];
  generator: "ai" | "rules";
  model: string | null;
  warnings: string[];
  prospects: number;
  created_at: string;
}

export interface Report extends Omit<ReportSummary, "prospects"> {
  content: ReportContent;
  prospects: Prospect[];
}
