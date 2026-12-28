export type CampaignStatus = "draft" | "active" | "paused" | "completed";

export interface Strategy {
  id: string;
  name: string;
  learn: string[];
  pitch: string[];
  objections: Record<string, string>;
  visit: string | null;
  team: string;
  buyers: string[];
}

export interface CampaignLead {
  id: string;
  name: string | null;
  phone_number: string | null;
  status: string;
  score: number;
  do_not_call: boolean;
  last_call_status: string | null;
  last_call_at: string | null;
  added_at: string;
}

export interface CampaignSummary {
  id: string;
  name: string;
  product_id: string | null;
  product_name: string | null;
  strategy: Strategy;
  strategy_auto: boolean;
  audience: string | null;
  purpose: string | null;
  status: CampaignStatus;
  leads: number;
  callable: number;
  calls: number;
  created_at: string;
  updated_at: string;
}

export interface Campaign extends CampaignSummary {
  lead_list: CampaignLead[];
}
