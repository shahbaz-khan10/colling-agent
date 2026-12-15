import { AIRequestError } from "@/lib/aiClient";
import type { ApiError } from "@/types/ai";
import type { STTHealth, STTModels, TranscribeOptions, TranscribeResponse } from "@/types/stt";

const BASE = "/api/stt";

async function readError(res: Response): Promise<AIRequestError> {
  try {
    const body = (await res.json()) as { error?: ApiError };
    if (body.error) return new AIRequestError(body.error.code, body.error.message, res.status);
  } catch {
    /* not JSON */
  }
  if (res.status === 413) return new AIRequestError("audio_too_large", "The file is too large.", 413);
  return new AIRequestError("http_error", `Request failed (HTTP ${res.status})`, res.status);
}

/** STT health answers 503 with a full body when the model is missing; return it either way. */
export async function getSTTHealth(): Promise<STTHealth> {
  const res = await fetch(`${BASE}/health`, { cache: "no-store" });
  if (res.status === 200 || res.status === 503) return (await res.json()) as STTHealth;
  throw await readError(res);
}

export async function getSTTModels(): Promise<STTModels> {
  const res = await fetch(`${BASE}/models`, { cache: "no-store" });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as STTModels;
}

export async function transcribe(opts: TranscribeOptions): Promise<TranscribeResponse> {
  const form = new FormData();
  form.append("file", opts.file, opts.file.name);
  form.append("language", opts.language);
  form.append("ai_reply", String(opts.aiReply));
  form.append("channel", "playground");
  if (opts.conversationId) form.append("conversation_id", opts.conversationId);
  else form.append("mode", opts.mode);

  let res: Response;
  try {
    res = await fetch(`${BASE}/transcribe`, { method: "POST", body: form, signal: opts.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new AIRequestError("network_error", "Could not reach the server.", 0);
  }
  if (!res.ok) throw await readError(res);
  return (await res.json()) as TranscribeResponse;
}
