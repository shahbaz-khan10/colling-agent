import type { AIHealth, ApiError, ChatResponse, Conversation, Message, ResponseMode } from "@/types/ai";

const BASE = "/api/ai";

/** localStorage key holding the conversation the AI Playground opens. */
export const PLAYGROUND_CONVERSATION_KEY = "ai-playground:conversation";

export class AIRequestError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function readError(res: Response): Promise<AIRequestError> {
  try {
    const body = (await res.json()) as { error?: ApiError };
    if (body.error) return new AIRequestError(body.error.code, body.error.message, res.status);
  } catch {
    /* not JSON */
  }
  return new AIRequestError("http_error", `Request failed (HTTP ${res.status})`, res.status);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}/${path}`, { cache: "no-store", ...init });
  } catch {
    throw new AIRequestError("network_error", "Could not reach the server.", 0);
  }
  if (!res.ok) throw await readError(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** AI health returns 503 with a full body when degraded; we want the body either way. */
export async function getAIHealth(): Promise<AIHealth> {
  const res = await fetch(`${BASE}/health`, { cache: "no-store" });
  if (res.status === 200 || res.status === 503) return (await res.json()) as AIHealth;
  throw await readError(res);
}

export const listConversations = (limit = 30) =>
  request<{ items: Conversation[]; total: number }>(`conversations?limit=${limit}`);
export const getMessages = (id: string) => request<{ items: Message[] }>(`conversations/${id}/messages`);
export const resetConversation = (id: string) => request<Conversation>(`conversations/${id}/reset`, { method: "POST" });
export const deleteConversation = (id: string) => request<void>(`conversations/${id}`, { method: "DELETE" });

interface SendOptions {
  message: string;
  conversationId: string | null;
  mode: ResponseMode;
  stream: boolean;
  signal?: AbortSignal;
  onStart?: (conversationId: string) => void;
  onDelta?: (text: string) => void;
}

/** Sends a message. With `stream`, calls onDelta for each sentence as it arrives. */
export async function sendMessage(opts: SendOptions): Promise<ChatResponse> {
  const payload = {
    message: opts.message,
    conversation_id: opts.conversationId,
    mode: opts.conversationId ? undefined : opts.mode,
    channel: "playground",
    stream: opts.stream,
  };
  let res: Response;
  try {
    res = await fetch(`${BASE}/chat`, { ...json(payload), signal: opts.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new AIRequestError("network_error", "Could not reach the server.", 0);
  }
  if (!res.ok) throw await readError(res);
  if (!opts.stream) return (await res.json()) as ChatResponse;

  // Parse server-sent events: blocks separated by a blank line.
  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      const parsed = data ? JSON.parse(data) : {};
      if (event === "start") opts.onStart?.(parsed.conversation_id);
      else if (event === "delta") opts.onDelta?.(parsed.text);
      else if (event === "done") return parsed as ChatResponse;
      else if (event === "error") throw new AIRequestError(parsed.code, parsed.message, 200);
    }
  }
  throw new AIRequestError("stream_incomplete", "The reply stream ended unexpectedly.", 200);
}
