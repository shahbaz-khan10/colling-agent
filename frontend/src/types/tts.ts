import type { ChatResponse, ResponseMode } from "@/types/ai";

export type Accent = "american" | "british" | "unspecified";
export type Gender = "male" | "female";
export type TTSFormat = "wav" | "mp3" | "pcm";

export interface Voice {
  id: string;
  label: string;
  language: string;
  accent: Accent;
  gender: Gender | null;
  description: string;
  accent_source: string | null;
}

export interface VoicesResponse {
  provider: string;
  model: string;
  default_voice: string;
  voices: Voice[];
  controls: { speed: boolean; speed_range: [number, number]; pitch: boolean; expressiveness: boolean; streaming: boolean };
  formats: TTSFormat[];
  unavailable_profiles: string[];
}

export interface TTSHealth {
  status: "ok" | "unavailable";
  ready: boolean;
  provider: string;
  model: string;
  model_available: boolean | null;
  model_loaded: boolean;
  device_requested: string;
  device: string | null;
  dtype: string | null;
  sample_rate: number | null;
  voices: number;
  streaming: boolean;
  max_text_chars: number;
  message: string | null;
}

export interface SynthesizeResponse {
  audio: {
    format: TTSFormat;
    mime_type: string;
    sample_rate: number;
    duration_s: number;
    size_bytes: number;
    audio_base64: string;
  };
  text: string;
  voice: Voice;
  language: string;
  speed: number;
  chunks: number;
  timing: { processing_ms: number; model_ms: number; first_chunk_ms: number | null; real_time_factor: number | null };
  provider: string;
  model: string;
  device: string | null;
}

export interface TTSChatResponse {
  chat: ChatResponse;
  speech: SynthesizeResponse | null;
  tts_error: { code: string; message: string } | null;
}

export interface SpeakOptions {
  text: string;
  voice: string;
  speed: number;
  format: TTSFormat;
  signal?: AbortSignal;
}

export interface SpeakReplyOptions {
  message: string;
  conversationId: string | null;
  mode: ResponseMode;
  voice: string;
  speed: number;
  format: TTSFormat;
  signal?: AbortSignal;
}
