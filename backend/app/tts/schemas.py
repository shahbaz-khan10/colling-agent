from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.schemas import ChatResponse
from app.models import ConversationChannel, ResponseMode


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SynthesizeRequest(_Strict):
    text: str = Field(min_length=1, max_length=5000)
    voice: str | None = Field(default=None, max_length=64, description="Voice id from GET /tts/voices")
    language: str | None = Field(default=None, max_length=8, description='ISO code, e.g. "en"')
    speed: float | None = Field(default=None, ge=0.8, le=1.25, description="1.0 = natural pace")
    format: Literal["wav", "mp3", "pcm"] | None = None
    sample_rate: int | None = Field(default=None, description="Output rate; default = model rate")
    response: Literal["json", "audio"] = Field(
        default="json", description='"json": metadata + base64 audio; "audio": raw audio bytes'
    )


class AudioRead(BaseModel):
    format: str
    mime_type: str
    sample_rate: int
    duration_s: float
    size_bytes: int
    audio_base64: str


class VoiceRead(BaseModel):
    id: str
    label: str
    language: str
    accent: Literal["american", "british", "unspecified"]
    gender: Literal["male", "female"] | None
    description: str
    accent_source: str | None


class SynthesisTimingRead(BaseModel):
    processing_ms: float = Field(description="Total generation time (model + post-processing)")
    model_ms: float
    first_chunk_ms: float | None = Field(description="Time until the first sentence chunk was ready (multi-chunk text)")
    real_time_factor: float | None = Field(description="processing time / audio duration; below 1 is faster than real time")


class SynthesizeResponse(BaseModel):
    audio: AudioRead
    text: str = Field(description="The text that was spoken, after cleanup")
    voice: VoiceRead
    language: str
    speed: float
    chunks: int
    timing: SynthesisTimingRead
    provider: str
    model: str
    device: str | None


class TTSChatRequest(_Strict):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: uuid.UUID | None = None
    mode: ResponseMode | None = None
    channel: ConversationChannel = ConversationChannel.API
    voice: str | None = Field(default=None, max_length=64)
    speed: float | None = Field(default=None, ge=0.8, le=1.25)
    format: Literal["wav", "mp3", "pcm"] | None = None


class TTSErrorRead(BaseModel):
    code: str
    message: str


class TTSChatResponse(BaseModel):
    chat: ChatResponse
    speech: SynthesizeResponse | None = Field(description="Audio of the AI reply; null if TTS failed")
    tts_error: TTSErrorRead | None = None


class VoiceControlsRead(BaseModel):
    speed: bool
    speed_range: tuple[float, float] = (0.8, 1.25)
    pitch: bool
    expressiveness: bool
    streaming: bool


class VoicesResponse(BaseModel):
    provider: str
    model: str
    default_voice: str
    voices: list[VoiceRead]
    controls: VoiceControlsRead
    formats: list[str]
    unavailable_profiles: list[str] = Field(description="Requested profiles this model cannot produce")


class TTSHealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    ready: bool
    provider: str
    model: str
    model_available: bool | None
    model_loaded: bool
    device_requested: str
    device: str | None
    dtype: str | None
    sample_rate: int | None
    voices: int
    streaming: bool
    max_text_chars: int
    message: str | None
