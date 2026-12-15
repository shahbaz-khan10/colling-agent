import { AIRequestError } from "@/lib/aiClient";
import type { ApiError } from "@/types/ai";
import type {
  SpeakOptions,
  SpeakReplyOptions,
  SynthesizeResponse,
  TTSChatResponse,
  TTSHealth,
  VoicesResponse,
} from "@/types/tts";

const BASE = "/api/tts";

async function readError(res: Response): Promise<AIRequestError> {
  try {
    const body = (await res.json()) as { error?: ApiError };
    if (body.error) return new AIRequestError(body.error.code, body.error.message, res.status);
  } catch {
    /* not JSON */
  }
  return new AIRequestError("http_error", `Request failed (HTTP ${res.status})`, res.status);
}

async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new AIRequestError("network_error", "Could not reach the server.", 0);
  }
  if (!res.ok) throw await readError(res);
  return (await res.json()) as T;
}

/** TTS health answers 503 with a full body when the model is missing; return it either way. */
export async function getTTSHealth(): Promise<TTSHealth> {
  const res = await fetch(`${BASE}/health`, { cache: "no-store" });
  if (res.status === 200 || res.status === 503) return (await res.json()) as TTSHealth;
  throw await readError(res);
}

export async function getVoices(): Promise<VoicesResponse> {
  const res = await fetch(`${BASE}/voices`, { cache: "no-store" });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as VoicesResponse;
}

export const speak = (o: SpeakOptions) =>
  post<SynthesizeResponse>("synthesize", { text: o.text, voice: o.voice, speed: o.speed, format: o.format }, o.signal);

export const speakReply = (o: SpeakReplyOptions) =>
  post<TTSChatResponse>(
    "chat",
    {
      message: o.message,
      conversation_id: o.conversationId,
      mode: o.conversationId ? undefined : o.mode,
      channel: "playground",
      voice: o.voice,
      speed: o.speed,
      format: o.format,
    },
    o.signal,
  );

/** Turns base64 audio from the API into an object URL for <audio> and downloads. */
export function audioUrl(base64: string, mime: string): string {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes], { type: mime }));
}
