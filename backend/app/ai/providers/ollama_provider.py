"""Ollama provider (local inference) over Ollama's HTTP API.

- Never pulls/downloads models: a missing model is a clear, actionable error.
- Checks each model's reported capabilities instead of assuming every Qwen
  (or other) model behaves the same; e.g. `think` is only sent to models that
  report the "thinking" capability, and embedding-only models are refused.
- Retries only transient failures (connection errors, 502/503/504) and never
  retries a generation that timed out, because that would double latency.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.ai.providers.base import (
    ChatMessage,
    ChatResult,
    GenerationOptions,
    LLMError,
    LLMProvider,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilityError,
    ModelInfo,
    ModelNotAvailableError,
    ProviderHealth,
    ProviderTimings,
    StreamChunk,
    TokenUsage,
)
from app.core.logging import get_logger


def ollama_headers(api_key: str | None) -> dict[str, str]:
    """Ollama itself has no sign-in; a gateway in front of a remote one checks this key."""
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


logger = get_logger(__name__)

_RETRYABLE_STATUS = {502, 503, 504}
_TAGS_TTL_SECONDS = 15.0
_SHOW_TTL_SECONDS = 300.0
_UNREACHABLE_MSG = (
    "Cannot connect to the Ollama server. Check that Ollama is running and that "
    "OLLAMA_BASE_URL is correct (inside Docker use host.docker.internal, not localhost)."
)


def normalize_model_name(name: str) -> str:
    """Ollama treats `name` and `name:latest` as the same model."""
    return name if ":" in name else f"{name}:latest"


def _ns_to_ms(value: Any) -> float | None:
    return round(value / 1_000_000, 2) if isinstance(value, int | float) else None


class _TransientError(Exception):
    def __init__(self, cause: Exception | None = None, status: int | None = None) -> None:
        super().__init__(str(cause or status))
        self.cause = cause
        self.status = status


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float,
        connect_timeout: float,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
        api_key: str | None = None,
    ) -> None:
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
            transport=transport,
            headers=ollama_headers(api_key),
        )
        self._tags_cache: tuple[float, list[ModelInfo]] | None = None
        self._show_cache: dict[str, tuple[float, ModelInfo]] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    # --- low-level HTTP with retry ---------------------------------------------

    async def _with_retry(self, operation: str, func):  # type: ignore[no-untyped-def]
        attempt = 0
        while True:
            try:
                return await func()
            except _TransientError as exc:
                if attempt >= self._max_retries:
                    if exc.status is not None:
                        raise LLMUnavailableError(
                            f"Ollama is temporarily unavailable (HTTP {exc.status}). Try again shortly."
                        ) from None
                    raise LLMUnavailableError(_UNREACHABLE_MSG) from None
                delay = self._retry_backoff * (2**attempt)
                logger.warning(
                    "Transient Ollama error, retrying",
                    extra={
                        "operation": operation,
                        "attempt": attempt + 1,
                        "delay_s": delay,
                        "error_type": type(exc.cause).__name__ if exc.cause else f"HTTP {exc.status}",
                    },
                )
                attempt += 1
                await asyncio.sleep(delay)

    def _raise_for_status(self, response: httpx.Response, *, model: str | None = None) -> None:
        if response.status_code < 400:
            return
        if response.status_code in _RETRYABLE_STATUS:
            raise _TransientError(status=response.status_code)
        try:
            error_text = str(response.json().get("error", ""))
        except (ValueError, AttributeError):
            error_text = response.text
        error_text = error_text[:300]
        if response.status_code == 404 and model and "not found" in error_text.lower():
            raise self._model_missing_error(model, installed=None)
        logger.warning(
            "Ollama returned an error",
            extra={"status_code": response.status_code, "ollama_error": error_text},
        )
        raise LLMResponseError(
            f"Ollama rejected the request (HTTP {response.status_code}): {error_text}"
        )

    async def _request_json(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None, model: str | None = None
    ) -> dict[str, Any]:
        async def call() -> dict[str, Any]:
            try:
                response = await self._client.request(method, path, json=json_body)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
                raise _TransientError(exc) from None
            except httpx.TimeoutException:
                raise LLMTimeoutError(
                    f"The model did not respond within {self._timeout:g} seconds."
                ) from None
            except httpx.HTTPError as exc:
                raise _TransientError(exc) from None
            self._raise_for_status(response, model=model)
            try:
                data = response.json()
            except ValueError:
                raise LLMResponseError("Ollama returned a response that is not valid JSON.") from None
            if not isinstance(data, dict):
                raise LLMResponseError("Ollama returned an unexpected response shape.")
            return data

        return await self._with_retry(f"{method} {path}", call)

    # --- models -----------------------------------------------------------------

    async def list_models(self, *, with_details: bool = False) -> list[ModelInfo]:
        now = time.monotonic()
        if self._tags_cache and now - self._tags_cache[0] < _TAGS_TTL_SECONDS:
            models = self._tags_cache[1]
        else:
            data = await self._request_json("GET", "/api/tags")
            models = []
            for raw in data.get("models", []) or []:
                details = raw.get("details") or {}
                models.append(
                    ModelInfo(
                        name=str(raw.get("name") or raw.get("model")),
                        size_bytes=raw.get("size"),
                        family=details.get("family"),
                        parameter_size=details.get("parameter_size"),
                        quantization=details.get("quantization_level"),
                    )
                )
            self._tags_cache = (now, models)
        if not with_details:
            return list(models)
        return list(await asyncio.gather(*(self._show(m) for m in models)))

    async def _show(self, base: ModelInfo) -> ModelInfo:
        cached = self._show_cache.get(base.name)
        if cached and time.monotonic() - cached[0] < _SHOW_TTL_SECONDS:
            return cached[1]
        data = await self._request_json("POST", "/api/show", json_body={"model": base.name}, model=base.name)
        caps = data.get("capabilities")
        context_length = None
        for key, value in (data.get("model_info") or {}).items():
            if key.endswith(".context_length") and isinstance(value, int):
                context_length = value
                break
        info = ModelInfo(
            name=base.name,
            size_bytes=base.size_bytes,
            family=base.family,
            parameter_size=base.parameter_size,
            quantization=base.quantization,
            capabilities=tuple(caps) if isinstance(caps, list) else None,
            context_length=context_length,
        )
        self._show_cache[base.name] = (time.monotonic(), info)
        return info

    def _model_missing_error(self, model: str, installed: list[str] | None) -> ModelNotAvailableError:
        message = (
            f"Model '{model}' is not installed in Ollama. Install it with "
            f"'ollama pull {model}', or set OLLAMA_MODEL to an installed model."
        )
        details: dict[str, object] | None = None
        if installed is not None:
            details = {"installed_models": installed}
        return ModelNotAvailableError(message, details=details)

    async def ensure_model_ready(self, model: str) -> ModelInfo:
        wanted = normalize_model_name(model)
        models = await self.list_models()
        match = next((m for m in models if normalize_model_name(m.name) == wanted), None)
        if match is None:
            # The list may be cached; re-check once before failing.
            self._tags_cache = None
            models = await self.list_models()
            match = next((m for m in models if normalize_model_name(m.name) == wanted), None)
        if match is None:
            raise self._model_missing_error(model, installed=sorted(m.name for m in models))
        info = await self._show(match)
        if info.supports("completion") is False:
            raise ModelCapabilityError(
                f"Model '{model}' cannot generate text (capabilities: "
                f"{', '.join(info.capabilities or ())}). Choose a chat/completion model."
            )
        return info

    # --- health -----------------------------------------------------------------

    async def health(self) -> ProviderHealth:
        start = time.perf_counter()
        try:
            version = await self._request_json("GET", "/api/version")
            latency = round((time.perf_counter() - start) * 1000, 2)
            ps = await self._request_json("GET", "/api/ps")
        except LLMError as exc:
            return ProviderHealth(reachable=False, version=None, latency_ms=None, error=exc.message)
        loaded = tuple(str(m.get("name")) for m in ps.get("models", []) or [])
        return ProviderHealth(
            reachable=True, version=version.get("version"), latency_ms=latency, loaded_models=loaded
        )

    # --- generation ---------------------------------------------------------------

    def _payload(
        self, messages: list[ChatMessage], model: str, options: GenerationOptions, info: ModelInfo, stream: bool
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": stream,
            "options": {
                "temperature": options.temperature,
                "top_p": options.top_p,
                "num_predict": options.max_tokens,
                "num_ctx": options.num_ctx,
            },
        }
        if options.keep_alive:
            payload["keep_alive"] = options.keep_alive
        if options.response_schema:
            payload["format"] = options.response_schema
        # Only models that report "thinking" accept the flag; for them it must be
        # set explicitly, because some default to reasoning (slow for phone calls).
        if info.supports("thinking"):
            payload["think"] = options.enable_thinking
        return payload

    @staticmethod
    def _result_from_final(data: dict[str, Any], content: str, model: str) -> ChatResult:
        prompt_tokens = data.get("prompt_eval_count")
        completion_tokens = data.get("eval_count")
        usage = None
        if isinstance(prompt_tokens, int) or isinstance(completion_tokens, int):
            usage = TokenUsage(
                prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
                completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
            )
        return ChatResult(
            content=content,
            model=str(data.get("model") or model),
            finish_reason=data.get("done_reason"),
            usage=usage,
            timings=ProviderTimings(
                load_ms=_ns_to_ms(data.get("load_duration")),
                prompt_eval_ms=_ns_to_ms(data.get("prompt_eval_duration")),
                generation_ms=_ns_to_ms(data.get("eval_duration")),
                total_ms=_ns_to_ms(data.get("total_duration")),
            ),
        )

    async def chat(
        self, messages: list[ChatMessage], *, model: str, options: GenerationOptions
    ) -> ChatResult:
        info = await self.ensure_model_ready(model)
        data = await self._request_json(
            "POST", "/api/chat", json_body=self._payload(messages, model, options, info, False), model=model
        )
        if "error" in data:
            raise LLMResponseError(f"Ollama error: {str(data['error'])[:300]}")
        message = data.get("message") or {}
        content = message.get("content")
        if not isinstance(content, str):
            raise LLMResponseError("Ollama response did not contain message content.")
        # Never surface `message.thinking`: internal reasoning is not part of the reply.
        return self._result_from_final(data, content.strip(), model)

    async def stream_chat(
        self, messages: list[ChatMessage], *, model: str, options: GenerationOptions
    ) -> AsyncIterator[StreamChunk]:
        info = await self.ensure_model_ready(model)
        payload = self._payload(messages, model, options, info, True)

        # Retries are only possible before the first token has been yielded.
        async def open_stream() -> httpx.Response:
            try:
                request = self._client.build_request("POST", "/api/chat", json=payload)
                response = await self._client.send(request, stream=True)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError) as exc:
                raise _TransientError(exc) from None
            except httpx.TimeoutException:
                raise LLMTimeoutError(
                    f"The model did not respond within {self._timeout:g} seconds."
                ) from None
            if response.status_code >= 400:
                await response.aread()
                await response.aclose()
                self._raise_for_status(response, model=model)
            return response

        response = await self._with_retry("POST /api/chat (stream)", open_stream)
        parts: list[str] = []
        try:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    raise LLMResponseError("Ollama sent a malformed stream chunk.") from None
                if "error" in data:
                    raise LLMResponseError(f"Ollama error: {str(data['error'])[:300]}")
                delta = (data.get("message") or {}).get("content") or ""
                if data.get("done"):
                    if delta:
                        parts.append(delta)
                        yield StreamChunk(delta=delta)
                    result = self._result_from_final(data, "".join(parts).strip(), model)
                    yield StreamChunk(delta="", done=True, result=result)
                    return
                if delta:
                    parts.append(delta)
                    yield StreamChunk(delta=delta)
        except httpx.TimeoutException:
            raise LLMTimeoutError(
                f"The model stopped responding (no data for {self._timeout:g} seconds)."
            ) from None
        except (httpx.RemoteProtocolError, httpx.ReadError):
            raise LLMUnavailableError("The connection to Ollama was lost during generation.") from None
        finally:
            await response.aclose()
        raise LLMResponseError("Ollama stream ended without a final message.")

    async def preload(self, model: str, keep_alive: str | None = None, *, num_ctx: int | None = None) -> None:
        """Load the model into memory (an empty prompt loads without generating)."""
        await self.ensure_model_ready(model)
        body: dict[str, Any] = {"model": model}
        if keep_alive:
            body["keep_alive"] = keep_alive
        if num_ctx:
            # Must match the chat requests: Ollama reloads the model for another context size.
            body["options"] = {"num_ctx": num_ctx}
        await self._request_json("POST", "/api/generate", json_body=body, model=model)
