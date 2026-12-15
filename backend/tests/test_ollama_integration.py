"""Real model tests: run against the configured Ollama + OLLAMA_MODEL.

Skipped (with the reason shown in the summary) when Ollama is unreachable
or the model is not installed. Assertions check behaviour, not exact wording.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from app.ai.providers import ChatMessage, LLMError
from app.ai.providers.ollama_provider import OllamaProvider
from app.ai.services import LLMService
from app.core.config import get_settings

pytestmark = [pytest.mark.ollama, pytest.mark.anyio]


@pytest.fixture
async def llm() -> AsyncIterator[LLMService]:
    settings = get_settings()
    provider = OllamaProvider(
        settings.ollama_base_url,
        timeout=max(settings.ollama_timeout, 120),
        connect_timeout=settings.ollama_connect_timeout,
        max_retries=0,
    )
    try:
        await provider.ensure_model_ready(settings.ollama_model)
    except LLMError as exc:
        await provider.aclose()
        pytest.skip(f"Ollama model not usable: {exc.message}")
    yield LLMService(provider, settings)
    await provider.aclose()


async def test_real_model_answers_and_reports_usage(llm: LLMService) -> None:
    result, metrics = await llm.generate(
        [
            ChatMessage("system", "Reply in one short sentence."),
            ChatMessage("user", "Say hello."),
        ]
    )
    assert result.content.strip()
    assert metrics.wall_ms > 0
    # Ollama reports token counts for completed generations.
    assert result.usage is not None and result.usage.completion_tokens


async def test_real_model_streams(llm: LLMService) -> None:
    deltas, final = [], None
    async for chunk, _ in llm.stream([ChatMessage("user", "Count from one to three in words.")]):
        if chunk.done:
            final = chunk.result
        elif chunk.delta:
            deltas.append(chunk.delta)
    assert deltas and final is not None
    assert "".join(deltas).strip() == final.content
