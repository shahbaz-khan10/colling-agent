export type EngineState = "idle" | "listening" | "customer_speaking" | "processing" | "ai_speaking" | "interrupted";

export interface ComponentStatus {
  ready: boolean;
  detail: string | null;
}

export interface RealtimeHealth {
  status: "ok" | "degraded" | "unavailable";
  vad: ComponentStatus;
  stt: ComponentStatus;
  ai: ComponentStatus;
  tts: ComponentStatus;
  active_sessions: number;
  max_sessions: number;
  websocket_path: string;
  audio_format: string;
  settings: {
    end_silence_ms: number;
    min_speech_ms: number;
    pre_roll_ms: number;
    max_utterance_s: number;
    incomplete_wait_ms: number;
    semantic_endpointing: boolean;
    barge_in_min_ms: number;
    response_delay_ms: number;
    response_timeout_s: number;
    silence_timeout_s: number;
    max_reprompts: number;
  };
  message: string | null;
}

/** Messages from the voice WebSocket. */
export type ServerEvent =
  | { type: "ready"; session_id: string; conversation_id: string | null; tts_available: boolean; sample_rate: number; end_silence_ms: number }
  | { type: "state"; state: EngineState; previous?: EngineState }
  | { type: "speech_started" }
  | { type: "speech_ended"; speech_ms: number; duration_ms: number; reason: string }
  | { type: "transcript"; turn: number; text: string; final: boolean; stt_ms: number }
  | { type: "waiting_for_more"; turn: number; wait_ms: number }
  | { type: "conversation"; conversation_id: string }
  | { type: "ai_reply"; turn: number; text: string; llm_ms: number; conversation_id: string }
  | { type: "audio"; turn: number; seq: number; text: string; format: string; sample_rate: number; duration_s: number; tts_ms: number; data: string }
  | { type: "stop_playback"; turn: number | null; reason: string }
  | { type: "turn_withdrawn"; turn: number; reason: string }
  | {
      type: "turn_metrics";
      turn: number;
      kind: string;
      stt_ms: number | null;
      llm_ms: number | null;
      tts_first_ms: number | null;
      response_ms: number | null;
      from_last_word_ms: number | null;
    }
  | { type: "text_only"; turn: number; text: string; reason: string }
  | { type: "ignored"; turn: number; reason: string }
  | { type: "error"; code: string; message: string; turn?: number | null; recoverable: boolean }
  | { type: "ended"; reason: string }
  | { type: "pong" };
