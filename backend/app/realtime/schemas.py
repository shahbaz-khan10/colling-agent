from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StartMessage(BaseModel):
    """First message on the WebSocket."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["start"]
    ticket: str | None = Field(default=None, max_length=100, description="From POST /realtime/ticket; valid once, for a minute.")
    conversation_id: uuid.UUID | None = Field(default=None, description="Continue an existing conversation's memory.")
    voice: str | None = Field(default=None, max_length=40)
    speed: float | None = Field(default=None, ge=0.8, le=1.25)
    sample_rate: Literal[16000] = 16000


class TicketRead(BaseModel):
    ticket: str


class ComponentStatus(BaseModel):
    ready: bool
    detail: str | None = None


class RealtimeSettingsRead(BaseModel):
    end_silence_ms: int
    min_speech_ms: int
    pre_roll_ms: int
    max_utterance_s: float
    incomplete_wait_ms: int
    semantic_endpointing: bool
    barge_in_min_ms: int
    response_delay_ms: int
    response_timeout_s: float
    silence_timeout_s: float
    max_reprompts: int


class RealtimeHealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    vad: ComponentStatus
    stt: ComponentStatus
    ai: ComponentStatus
    tts: ComponentStatus
    active_sessions: int
    max_sessions: int
    websocket_path: str
    audio_format: str
    settings: RealtimeSettingsRead
    message: str | None = None


class ConversationEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn: int | None
    event_type: str
    state: str | None
    duration_ms: float | None
    data: dict[str, Any]
    created_at: datetime


class ConversationEventsResponse(BaseModel):
    items: list[ConversationEventRead]
