"""Model access with measurement: wraps a provider, applies configured
generation settings and logs latency, model and token usage per request."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from typing import Any

from app.ai.providers import (
    ChatMessage,
    ChatResult,
    GenerationOptions,
    LLMError,
    LLMProvider,
    ModelInfo,
    StreamChunk,
)
from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger("app.ai.llm")


@dataclass(frozen=True)
class GenerationMetrics:
    wall_ms: float
    first_token_ms: float | None = None


@dataclass(frozen=True)
class ModelStatus:
    provider: str
    provider_reachable: bool
    provider_version: str | None
    model: str
    model_available: bool | None
    model_loaded: bool | None
    capabilities: tuple[str, ...] | None
    latency_ms: float | None
    message: str | None

    @property
    def status(self) -> str:
        if not self.provider_reachable:
            return "unavailable"
        return "ok" if self.model_available else "degraded"


class LLMService:
    def __init__(self, provider: LLMProvider, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings

    @property
    def model(self) -> str:
        return self.settings.ollama_model

    @property
    def streaming_enabled(self) -> bool:
        return self.settings.ai_streaming_enabled

    def options(self, **changes: Any) -> GenerationOptions:
        s = self.settings
        options = GenerationOptions(
            temperature=s.ai_temperature,
            top_p=s.ai_top_p,
            max_tokens=s.ai_max_tokens,
            num_ctx=s.ai_num_ctx,
            enable_thinking=s.ai_enable_thinking,
            keep_alive=s.ollama_keep_alive,
        )
        return replace(options, **changes) if changes else options

    def _log(
        self,
        status: str,
        metrics: GenerationMetrics,
        result: ChatResult | None,
        *,
        streamed: bool,
        error: LLMError | None = None,
        stopped_early: bool = False,
    ) -> None:
        extra: dict[str, object] = {
            "provider": self.provider.name,
            "model": result.model if result else self.model,
            "status": status,
            "streamed": streamed,
            "wall_ms": metrics.wall_ms,
            "first_token_ms": metrics.first_token_ms,
            "stopped_early": stopped_early,
        }
        if result is not None:
            extra.update(
                provider_total_ms=result.timings.total_ms,
                load_ms=result.timings.load_ms,
                prompt_eval_ms=result.timings.prompt_eval_ms,
                generation_ms=result.timings.generation_ms,
                # Only what the provider returned; never estimated.
                prompt_tokens=result.usage.prompt_tokens if result.usage else None,
                completion_tokens=result.usage.completion_tokens if result.usage else None,
                finish_reason=result.finish_reason,
            )
        if error is not None:
            extra["error_code"] = error.code
        logger.log(20 if status == "ok" else 30, "llm generation", extra=extra)

    async def generate(
        self, messages: list[ChatMessage], *, options: GenerationOptions | None = None
    ) -> tuple[ChatResult, GenerationMetrics]:
        start = time.perf_counter()
        try:
            result = await self.provider.chat(messages, model=self.model, options=options or self.options())
        except LLMError as exc:
            metrics = GenerationMetrics(wall_ms=round((time.perf_counter() - start) * 1000, 2))
            self._log("error", metrics, None, streamed=False, error=exc)
            raise
        metrics = GenerationMetrics(wall_ms=round((time.perf_counter() - start) * 1000, 2))
        self._log("ok", metrics, result, streamed=False)
        return result, metrics

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[tuple[StreamChunk, GenerationMetrics]]:
        """Yields chunks together with running metrics. Logs once at the end,
        including when the consumer stops early (generator closed)."""
        start = time.perf_counter()
        first_token_ms: float | None = None
        result: ChatResult | None = None
        status = "ok"
        error: LLMError | None = None
        try:
            async for chunk in self.provider.stream_chat(messages, model=self.model, options=self.options()):
                if chunk.delta and first_token_ms is None:
                    first_token_ms = round((time.perf_counter() - start) * 1000, 2)
                if chunk.done:
                    result = chunk.result
                yield chunk, GenerationMetrics(
                    wall_ms=round((time.perf_counter() - start) * 1000, 2), first_token_ms=first_token_ms
                )
        except LLMError as exc:
            status, error = "error", exc
            raise
        finally:
            metrics = GenerationMetrics(
                wall_ms=round((time.perf_counter() - start) * 1000, 2), first_token_ms=first_token_ms
            )
            self._log(status, metrics, result, streamed=True, error=error, stopped_early=result is None and error is None)

    async def ensure_ready(self) -> ModelInfo:
        """Fail fast (before any state changes) if the configured model cannot be used."""
        return await self.provider.ensure_model_ready(self.model)

    async def models(self) -> list[ModelInfo]:
        return await self.provider.list_models(with_details=True)

    async def status(self) -> ModelStatus:
        health = await self.provider.health()
        if not health.reachable:
            return ModelStatus(
                provider=self.provider.name,
                provider_reachable=False,
                provider_version=None,
                model=self.model,
                model_available=None,
                model_loaded=None,
                capabilities=None,
                latency_ms=None,
                message=health.error,
            )
        available: bool | None
        capabilities = None
        message = None
        try:
            info = await self.provider.ensure_model_ready(self.model)
            available, capabilities = True, info.capabilities
        except LLMError as exc:
            available, message = False, exc.message
        loaded_names = {name.split(":latest")[0] for name in health.loaded_models}
        loaded = self.model in health.loaded_models or self.model.split(":latest")[0] in loaded_names
        return ModelStatus(
            provider=self.provider.name,
            provider_reachable=True,
            provider_version=health.version,
            model=self.model,
            model_available=available,
            model_loaded=loaded,
            capabilities=capabilities,
            latency_ms=health.latency_ms,
            message=message,
        )

    async def preload(self) -> None:
        start = time.perf_counter()
        try:
            await self.provider.preload(
                self.model, self.settings.ollama_keep_alive, num_ctx=self.settings.ai_num_ctx
            )
        except LLMError as exc:
            logger.warning("Model preload skipped", extra={"model": self.model, "reason": exc.message})
            return
        logger.info(
            "Model preloaded",
            extra={"model": self.model, "wall_ms": round((time.perf_counter() - start) * 1000, 2)},
        )
