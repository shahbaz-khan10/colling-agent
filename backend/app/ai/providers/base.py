"""Provider-neutral LLM interface.

Everything outside `app/ai/providers/` talks to models only through
`LLMProvider` and the dataclasses below, so another backend (vLLM,
llama.cpp server, ...) can be added without touching business logic.
"""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class GenerationOptions:
    temperature: float
    top_p: float
    max_tokens: int
    num_ctx: int
    enable_thinking: bool = False
    keep_alive: str | None = None
    # A JSON schema the reply must follow (None = free text).
    response_schema: dict[str, Any] | None = None


@dataclass(frozen=True)
class TokenUsage:
    """Only filled from numbers the provider actually returned."""

    prompt_tokens: int | None
    completion_tokens: int | None

    @property
    def total_tokens(self) -> int | None:
        if self.prompt_tokens is None or self.completion_tokens is None:
            return None
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class ProviderTimings:
    """Durations reported by the provider itself, in milliseconds (None if not reported)."""

    load_ms: float | None = None
    prompt_eval_ms: float | None = None
    generation_ms: float | None = None
    total_ms: float | None = None


@dataclass(frozen=True)
class ChatResult:
    content: str
    model: str
    finish_reason: str | None
    usage: TokenUsage | None
    timings: ProviderTimings = field(default_factory=ProviderTimings)


@dataclass(frozen=True)
class StreamChunk:
    """A piece of a streamed reply. The last chunk has `done=True` and carries `result`."""

    delta: str
    done: bool = False
    result: ChatResult | None = None


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_bytes: int | None = None
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    # None = provider did not report capabilities (unknown, not "none").
    capabilities: tuple[str, ...] | None = None
    context_length: int | None = None

    def supports(self, capability: str) -> bool | None:
        return None if self.capabilities is None else capability in self.capabilities


@dataclass(frozen=True)
class ProviderHealth:
    reachable: bool
    version: str | None
    latency_ms: float | None
    loaded_models: tuple[str, ...] = ()
    error: str | None = None


# --- Errors -------------------------------------------------------------------


class LLMError(Exception):
    """Base class for provider errors. `message` is safe to show to API clients."""

    code = "llm_error"

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class LLMUnavailableError(LLMError):
    code = "llm_unavailable"


class LLMTimeoutError(LLMError):
    code = "llm_timeout"


class ModelNotAvailableError(LLMError):
    code = "model_not_available"


class ModelCapabilityError(LLMError):
    code = "model_not_supported"


class LLMResponseError(LLMError):
    code = "llm_bad_response"


# --- Interface ----------------------------------------------------------------


class LLMProvider(abc.ABC):
    name: str

    @abc.abstractmethod
    async def health(self) -> ProviderHealth: ...

    @abc.abstractmethod
    async def list_models(self, *, with_details: bool = False) -> list[ModelInfo]: ...

    @abc.abstractmethod
    async def ensure_model_ready(self, model: str) -> ModelInfo:
        """Return model info, or raise ModelNotAvailableError / ModelCapabilityError.
        Must never download a model."""

    @abc.abstractmethod
    async def chat(
        self, messages: list[ChatMessage], *, model: str, options: GenerationOptions
    ) -> ChatResult: ...

    @abc.abstractmethod
    def stream_chat(
        self, messages: list[ChatMessage], *, model: str, options: GenerationOptions
    ) -> AsyncIterator[StreamChunk]: ...

    async def preload(self, model: str, keep_alive: str | None = None, *, num_ctx: int | None = None) -> None:  # noqa: B027
        """Optionally load a model into memory. Default: no-op."""

    async def aclose(self) -> None:  # noqa: B027
        """Release network resources."""
