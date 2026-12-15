"""Request/response contracts for /api/v1/ai."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ConversationChannel, MessageRole, ResponseMode

# Hard ceiling for request validation; the configurable limit
# (AI_MAX_INPUT_CHARS) is enforced by the service with a clear message.
_ABSOLUTE_MAX_INPUT = 20_000


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- requests -------------------------------------------------------------------


class ChatRequest(_Strict):
    message: str = Field(min_length=1, max_length=_ABSOLUTE_MAX_INPUT)
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Continue this conversation. Omit to start a new one."
    )
    mode: ResponseMode | None = Field(
        default=None, description="Response mode for a NEW conversation (default: phone)."
    )
    channel: ConversationChannel = ConversationChannel.API
    stream: bool = Field(
        default=False, description="Stream the reply as server-sent events, sentence by sentence."
    )

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ConversationCreate(_Strict):
    mode: ResponseMode = ResponseMode.PHONE
    channel: ConversationChannel = ConversationChannel.API
    title: str | None = Field(default=None, max_length=200)
    external_ref: str | None = Field(default=None, max_length=200)


# --- responses ------------------------------------------------------------------


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    channel: ConversationChannel
    response_mode: ResponseMode
    external_ref: str | None
    model: str | None
    message_count: int
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationRead]
    total: int
    limit: int
    offset: int


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    sequence: int
    role: MessageRole
    content: str
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: float | None
    finish_reason: str | None
    created_at: datetime


class MessageList(BaseModel):
    conversation_id: uuid.UUID
    items: list[MessageRead]


class TokenUsageRead(BaseModel):
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None


class LatencyRead(BaseModel):
    total_ms: float = Field(description="Whole request: context, generation, storage")
    model_ms: float = Field(description="Time spent waiting on the model")
    first_token_ms: float | None = Field(description="Streaming only: time to the first token")


class GuardrailRead(BaseModel):
    triggered: bool
    rules: list[str]
    truncated: bool


class KnowledgeSourceRead(BaseModel):
    source: str = Field(description='"product:<id>", "document:<id>#p<page>", "product:<id>#faq" or "retrieval:<note>"')
    kind: str = Field(description="fact (catalogue data), excerpt (searched text) or note")
    product_id: str | None
    name: str | None = None
    primary: bool = Field(default=False, description="The product this answer is mainly about")


class KnowledgeUsedRead(BaseModel):
    """What the reply was based on; the reply text itself is AI wording."""

    snippets: int
    retrieval_ms: float | None
    products: list[str]
    sources: list[KnowledgeSourceRead]


class ChatResponse(BaseModel):
    conversation_id: uuid.UUID
    user_message: MessageRead
    reply: MessageRead
    model: str
    usage: TokenUsageRead | None = Field(description="null when the provider reported no token counts")
    latency: LatencyRead
    guardrails: GuardrailRead
    knowledge: KnowledgeUsedRead


class ModelRead(BaseModel):
    name: str
    size_bytes: int | None
    family: str | None
    parameter_size: str | None
    quantization: str | None
    capabilities: list[str] | None
    context_length: int | None
    is_configured: bool


class ModelsResponse(BaseModel):
    provider: str
    configured_model: str
    configured_model_installed: bool
    models: list[ModelRead]


class AIHealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    provider: str
    provider_reachable: bool
    provider_version: str | None
    model: str
    model_available: bool | None
    model_loaded: bool | None
    capabilities: list[str] | None
    streaming_enabled: bool
    default_mode: ResponseMode
    english_variant: str
    latency_ms: float | None
    message: str | None
