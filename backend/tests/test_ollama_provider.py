"""OllamaProvider against a mocked Ollama HTTP API (no real server needed)."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from app.ai.providers import (
    ChatMessage,
    GenerationOptions,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelCapabilityError,
    ModelNotAvailableError,
)
from app.ai.providers.ollama_provider import OllamaProvider

pytestmark = pytest.mark.anyio

OPTS = GenerationOptions(temperature=0.4, top_p=0.9, max_tokens=64, num_ctx=4096, keep_alive="5m")
MSGS = [ChatMessage("system", "be brief"), ChatMessage("user", "hi")]

TAGS = {
    "models": [
        {"name": "qwen3.5:4b", "size": 3_000_000_000, "details": {"family": "qwen35", "parameter_size": "4B"}},
        {"name": "gemma3:latest", "size": 3_000_000_000, "details": {"family": "gemma3"}},
        {"name": "bge-m3:latest", "size": 1_000_000_000, "details": {"family": "bert"}},
    ]
}
CAPS = {
    "qwen3.5:4b": ["completion", "tools", "thinking"],
    "gemma3:latest": ["completion", "vision"],
    "bge-m3:latest": ["embedding"],
}


class FakeOllama:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []
        self.chat_handler: Callable[[dict], httpx.Response] = lambda body: httpx.Response(
            200,
            json={
                "model": body["model"],
                "message": {"role": "assistant", "content": " Hello there. "},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 12,
                "eval_count": 4,
                "total_duration": 2_000_000_000,
                "load_duration": 500_000_000,
                "eval_duration": 1_000_000_000,
            },
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(200, json=TAGS)
        if path == "/api/show":
            return httpx.Response(200, json={"capabilities": CAPS[body["model"]], "model_info": {"x.context_length": 4096}})
        if path == "/api/chat":
            return self.chat_handler(body)
        if path == "/api/version":
            return httpx.Response(200, json={"version": "9.9.9"})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
        return httpx.Response(404, json={"error": "unexpected path"})

    def paths(self) -> list[str]:
        return [p for _, p, _ in self.calls]


def make(fake: FakeOllama, **kwargs: object) -> OllamaProvider:
    return OllamaProvider(
        "http://ollama.test",
        timeout=5,
        connect_timeout=1,
        retry_backoff=0,
        transport=httpx.MockTransport(fake),
        **kwargs,  # type: ignore[arg-type]
    )


async def test_missing_model_gives_actionable_error_and_never_pulls() -> None:
    fake = FakeOllama()
    provider = make(fake)
    with pytest.raises(ModelNotAvailableError) as exc_info:
        await provider.chat(MSGS, model="qwen3.5:9b", options=OPTS)
    assert "ollama pull qwen3.5:9b" in exc_info.value.message
    assert exc_info.value.details == {"installed_models": ["bge-m3:latest", "gemma3:latest", "qwen3.5:4b"]}
    assert "/api/pull" not in fake.paths() and "/api/chat" not in fake.paths()


async def test_embedding_only_model_is_refused() -> None:
    with pytest.raises(ModelCapabilityError, match="cannot generate text"):
        await make(FakeOllama()).ensure_model_ready("bge-m3")


async def test_name_without_tag_matches_latest() -> None:
    info = await make(FakeOllama()).ensure_model_ready("gemma3")
    assert info.name == "gemma3:latest"


async def test_chat_payload_and_result_for_thinking_model() -> None:
    fake = FakeOllama()
    result = await make(fake).chat(MSGS, model="qwen3.5:4b", options=OPTS)

    body = next(b for _, p, b in fake.calls if p == "/api/chat")
    assert body["think"] is False  # thinking-capable model: explicitly disabled
    assert body["stream"] is False
    assert body["keep_alive"] == "5m"
    assert body["options"] == {"temperature": 0.4, "top_p": 0.9, "num_predict": 64, "num_ctx": 4096}
    assert body["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]

    assert result.content == "Hello there."
    assert result.usage is not None and (result.usage.prompt_tokens, result.usage.completion_tokens) == (12, 4)
    assert result.timings.total_ms == 2000.0 and result.timings.load_ms == 500.0
    assert result.finish_reason == "stop"


async def test_think_flag_not_sent_to_models_without_thinking() -> None:
    fake = FakeOllama()
    await make(fake).chat(MSGS, model="gemma3", options=OPTS)
    body = next(b for _, p, b in fake.calls if p == "/api/chat")
    assert "think" not in body


async def test_usage_is_none_when_provider_reports_no_counts() -> None:
    fake = FakeOllama()
    fake.chat_handler = lambda body: httpx.Response(
        200, json={"model": "qwen3.5:4b", "message": {"content": "Hi."}, "done": True}
    )
    result = await make(fake).chat(MSGS, model="qwen3.5:4b", options=OPTS)
    assert result.usage is None


async def test_transient_503_is_retried_then_succeeds() -> None:
    fake = FakeOllama()
    attempts = {"n": 0}
    ok = fake.chat_handler

    def flaky(body: dict) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(503, json={"error": "busy"}) if attempts["n"] < 3 else ok(body)

    fake.chat_handler = flaky
    result = await make(fake, max_retries=2).chat(MSGS, model="qwen3.5:4b", options=OPTS)
    assert result.content == "Hello there." and attempts["n"] == 3


async def test_retries_exhausted_raises_unavailable() -> None:
    fake = FakeOllama()
    fake.chat_handler = lambda body: httpx.Response(503, json={"error": "busy"})
    with pytest.raises(LLMUnavailableError, match="temporarily unavailable"):
        await make(fake, max_retries=1).chat(MSGS, model="qwen3.5:4b", options=OPTS)
    assert fake.paths().count("/api/chat") == 2


async def test_connection_refused_is_unavailable_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    provider = OllamaProvider(
        "http://ollama.test", timeout=5, connect_timeout=1, retry_backoff=0, max_retries=1,
        transport=httpx.MockTransport(refuse),
    )
    with pytest.raises(LLMUnavailableError, match="host.docker.internal"):
        await provider.list_models()
    health = await provider.health()
    assert health.reachable is False and health.error


async def test_generation_timeout_is_not_retried() -> None:
    fake = FakeOllama()

    def slow(body: dict) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    fake.chat_handler = slow
    with pytest.raises(LLMTimeoutError, match="within 5 seconds"):
        await make(fake).chat(MSGS, model="qwen3.5:4b", options=OPTS)
    assert fake.paths().count("/api/chat") == 1


async def test_ollama_error_text_is_surfaced() -> None:
    fake = FakeOllama()
    fake.chat_handler = lambda body: httpx.Response(
        500, json={"error": "model requires more system memory (9.1 GiB) than is available"}
    )
    with pytest.raises(LLMResponseError, match="more system memory"):
        await make(fake).chat(MSGS, model="qwen3.5:4b", options=OPTS)


def _ndjson(*objs: dict) -> bytes:
    return b"".join(json.dumps(o).encode() + b"\n" for o in objs)


async def test_stream_yields_deltas_then_final_result() -> None:
    fake = FakeOllama()
    fake.chat_handler = lambda body: httpx.Response(
        200,
        content=_ndjson(
            {"message": {"content": "Hel"}, "done": False},
            {"message": {"content": "lo."}, "done": False},
            {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 2, "prompt_eval_count": 5},
        ),
    )
    chunks = [c async for c in make(fake).stream_chat(MSGS, model="qwen3.5:4b", options=OPTS)]
    assert [c.delta for c in chunks if not c.done] == ["Hel", "lo."]
    final = chunks[-1]
    assert final.done and final.result is not None
    assert final.result.content == "Hello." and final.result.usage.completion_tokens == 2  # type: ignore[union-attr]
    body = next(b for _, p, b in fake.calls if p == "/api/chat")
    assert body["stream"] is True


async def test_stream_error_line_raises() -> None:
    fake = FakeOllama()
    fake.chat_handler = lambda body: httpx.Response(
        200, content=_ndjson({"message": {"content": "Hi"}, "done": False}, {"error": "out of memory"})
    )
    with pytest.raises(LLMResponseError, match="out of memory"):
        async for _ in make(fake).stream_chat(MSGS, model="qwen3.5:4b", options=OPTS):
            pass


async def test_health_reports_version_and_loaded_models() -> None:
    health = await make(FakeOllama()).health()
    assert health.reachable and health.version == "9.9.9" and health.loaded_models == ("qwen3.5:4b",)


async def test_preload_uses_the_context_size_of_the_chat() -> None:
    """Ollama reloads a model (~8 s) when the context size differs from the loaded one."""
    import json

    bodies: list[dict[str, object]] = []
    fake = FakeOllama()

    def record(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/generate":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"done": True})
        return fake(request)

    provider = make(fake)
    provider._client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(record))
    model = (await provider.list_models())[0].name
    await provider.preload(model, "10m", num_ctx=8192)
    assert bodies == [{"model": model, "keep_alive": "10m", "options": {"num_ctx": 8192}}]
