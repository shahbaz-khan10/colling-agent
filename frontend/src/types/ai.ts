export type ResponseMode = "phone" | "chat";
export type MessageRole = "system" | "user" | "assistant";

export interface Conversation {
  id: string;
  title: string | null;
  channel: "playground" | "api" | "phone";
  response_mode: ResponseMode;
  external_ref: string | null;
  model: string | null;
  message_count: number;
  last_message_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  conversation_id: string;
  sequence: number;
  role: MessageRole;
  content: string;
  model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  latency_ms: number | null;
  finish_reason: string | null;
  created_at: string;
}

export interface ChatResponse {
  conversation_id: string;
  user_message: Message;
  reply: Message;
  model: string;
  usage: { prompt_tokens: number | null; completion_tokens: number | null; total_tokens: number | null } | null;
  latency: { total_ms: number; model_ms: number; first_token_ms: number | null };
  guardrails: { triggered: boolean; rules: string[]; truncated: boolean };
  /** Catalogue knowledge the reply was based on (Phase 6). */
  knowledge?: {
    snippets: number;
    retrieval_ms: number | null;
    products: string[];
    sources: { source: string; kind: string; product_id: string | null; name?: string | null; primary?: boolean }[];
  };
}

export interface AIHealth {
  status: "ok" | "degraded" | "unavailable";
  provider: string;
  provider_reachable: boolean;
  provider_version: string | null;
  model: string;
  model_available: boolean | null;
  model_loaded: boolean | null;
  capabilities: string[] | null;
  streaming_enabled: boolean;
  default_mode: ResponseMode;
  english_variant: string;
  latency_ms: number | null;
  message: string | null;
}

export interface ApiError {
  code: string;
  message: string;
}
