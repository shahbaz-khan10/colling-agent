"""Test doubles for the LLM provider."""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.ai.providers import (
    ChatMessage,
    ChatResult,
    GenerationOptions,
    LLMProvider,
    LLMUnavailableError,
    ModelInfo,
    ModelNotAvailableError,
    ProviderHealth,
    StreamChunk,
    TokenUsage,
)

FAKE_MODEL = "fake-model:1b"


class FakeProvider(LLMProvider):
    """Returns scripted replies and records every request it receives."""

    name = "fake"

    def __init__(
        self,
        replies: list[str] | None = None,
        *,
        installed: tuple[str, ...] = (FAKE_MODEL,),
        reachable: bool = True,
        report_usage: bool = True,
    ) -> None:
        self.replies = list(replies or ["Thanks for asking. How can I help you today?"])
        self.installed = installed
        self.reachable = reachable
        self.report_usage = report_usage
        self.requests: list[list[ChatMessage]] = []
        self.closed = False

    def _next_reply(self) -> str:
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    def _check(self, model: str) -> None:
        if not self.reachable:
            raise LLMUnavailableError("Cannot connect to the fake provider.")
        if model not in self.installed:
            raise ModelNotAvailableError(
                f"Model '{model}' is not installed.", details={"installed_models": list(self.installed)}
            )

    def _result(self, content: str, model: str) -> ChatResult:
        usage = TokenUsage(prompt_tokens=42, completion_tokens=len(content.split())) if self.report_usage else None
        return ChatResult(content=content, model=model, finish_reason="stop", usage=usage)

    async def health(self) -> ProviderHealth:
        if not self.reachable:
            return ProviderHealth(reachable=False, version=None, latency_ms=None, error="unreachable")
        return ProviderHealth(reachable=True, version="test", latency_ms=1.0, loaded_models=self.installed)

    async def list_models(self, *, with_details: bool = False) -> list[ModelInfo]:
        if not self.reachable:
            raise LLMUnavailableError("Cannot connect to the fake provider.")
        return [ModelInfo(name=n, capabilities=("completion",)) for n in self.installed]

    async def ensure_model_ready(self, model: str) -> ModelInfo:
        self._check(model)
        return ModelInfo(name=model, capabilities=("completion",))

    async def chat(self, messages: list[ChatMessage], *, model: str, options: GenerationOptions) -> ChatResult:
        self._check(model)
        self.requests.append(list(messages))
        return self._result(self._next_reply(), model)

    async def stream_chat(
        self, messages: list[ChatMessage], *, model: str, options: GenerationOptions
    ) -> AsyncIterator[StreamChunk]:
        self._check(model)
        self.requests.append(list(messages))
        content = self._next_reply()
        words = content.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(delta=word if i == 0 else " " + word)
        yield StreamChunk(delta="", done=True, result=self._result(content, model))

    async def aclose(self) -> None:
        self.closed = True
