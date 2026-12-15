import type { ChatResponse, ResponseMode } from "@/types/ai";

export interface STTHealth {
  status: "ok" | "unavailable";
  ready: boolean;
  provider: string;
  model: string;
  model_available: boolean | null;
  model_loaded: boolean;
  device_requested: string;
  device: string | null;
  compute_type: string;
  language: string;
  vad_filter: boolean;
  max_file_mb: number;
  max_duration_seconds: number;
  message: string | null;
}

export interface STTFormat {
  id: string;
  label: string;
  extensions: string[];
}

export interface STTModels {
  provider: string;
  configured_model: string;
  configured_model_available: boolean | null;
  supported_models: string[];
  supported_formats: STTFormat[];
  download_command: string;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
  avg_logprob: number | null;
  no_speech_prob: number | null;
  low_confidence: boolean;
}

export interface Transcription {
  text: string;
  no_speech: boolean;
  has_low_confidence: boolean;
  language: string | null;
  language_probability: number | null;
  audio_duration_s: number;
  speech_duration_s: number | null;
  processing_ms: number;
  total_ms: number;
  model: string;
  device: string;
  compute_type: string;
  detected_format: string;
  segments: TranscriptSegment[];
}

export interface TranscribeResponse {
  transcription: Transcription;
  ai_requested: boolean;
  ai_response: ChatResponse | null;
  ai_skipped_reason: "no_speech" | null;
  ai_error: { code: string; message: string } | null;
}

export interface TranscribeOptions {
  file: File;
  language: string;
  aiReply: boolean;
  conversationId: string | null;
  mode: ResponseMode;
  signal?: AbortSignal;
}
