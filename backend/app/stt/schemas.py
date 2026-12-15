from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.ai.schemas import ChatResponse


class SegmentRead(BaseModel):
    start: float = Field(description="Seconds from the start of the audio")
    end: float
    text: str
    avg_logprob: float | None
    no_speech_prob: float | None
    low_confidence: bool = Field(description="The model was unsure about this segment")


class TranscriptionRead(BaseModel):
    text: str = Field(description="Empty when no speech was recognised")
    no_speech: bool
    has_low_confidence: bool
    language: str | None
    language_probability: float | None
    audio_duration_s: float
    speech_duration_s: float | None = Field(description="Speech left after voice-activity filtering")
    processing_ms: float = Field(description="Time spent in the speech model")
    total_ms: float = Field(description="Validation + transcription")
    model: str
    device: str
    compute_type: str
    detected_format: str
    segments: list[SegmentRead]


class AIErrorRead(BaseModel):
    code: str
    message: str


class TranscribeResponse(BaseModel):
    transcription: TranscriptionRead
    ai_requested: bool
    ai_response: ChatResponse | None = Field(description="Phase 2 chat result when ai_reply=true")
    ai_skipped_reason: Literal["no_speech"] | None = None
    ai_error: AIErrorRead | None = Field(
        default=None, description="Set when the AI reply failed; the transcription is still returned"
    )


class STTHealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    ready: bool
    provider: str
    model: str
    model_available: bool | None
    model_loaded: bool
    device_requested: str
    device: str | None
    compute_type: str
    language: str
    vad_filter: bool
    max_file_mb: float
    max_duration_seconds: float
    message: str | None


class STTFormat(BaseModel):
    id: str
    label: str
    extensions: list[str]


class STTModelsResponse(BaseModel):
    provider: str
    configured_model: str
    configured_model_available: bool | None
    supported_models: list[str]
    supported_formats: list[STTFormat]
    download_command: str
