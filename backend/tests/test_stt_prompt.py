"""Live speech recognition is told the product names and sales words up front."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from app.core.config import Settings
from app.stt.service import STTService


class _Provider:
    def __init__(self) -> None:
        self.options: Any = None

    async def transcribe_samples(self, samples: Any, options: Any) -> Any:
        self.options = options

        class _Result:
            model, no_speech = "test", False

        return _Result()


@pytest.mark.anyio
async def test_live_speech_gets_the_product_names() -> None:
    provider = _Provider()
    service = STTService(provider, Settings(stt_prompt="Sales call about cars."))  # type: ignore[arg-type]

    async def names() -> list[str]:
        return ["Metro 1.3 Sedan", "Breeze 1.0 Hatchback"]

    service.vocabulary = names
    await service.transcribe_samples(np.zeros(1600, dtype=np.float32))
    assert provider.options.prompt == "Sales call about cars. Our products: Metro 1.3 Sedan, Breeze 1.0 Hatchback."


@pytest.mark.anyio
async def test_speech_works_when_the_catalogue_fails() -> None:
    provider = _Provider()
    service = STTService(provider, Settings(stt_prompt="Sales call."))  # type: ignore[arg-type]

    async def broken() -> list[str]:
        raise RuntimeError("database down")

    service.vocabulary = broken
    await service.transcribe_samples(np.zeros(1600, dtype=np.float32))
    assert provider.options.prompt == "Sales call."


def test_product_names_are_given_without_shared_words_and_years() -> None:
    from app.stt.service import compact_names

    names = ["Demo Motors Breeze 1.0 Hatchback 2026", "Demo Motors Metro 1.3 Sedan 2026", "Demo Motors Trek SUV 2026"]
    assert compact_names(names) == ["Demo Motors", "Breeze 1.0 Hatchback", "Metro 1.3 Sedan", "Trek SUV"]
    assert compact_names([]) == []
    assert compact_names(["Breeze 1.0 Hatchback"]) == ["Breeze 1.0 Hatchback"]


@pytest.mark.anyio
async def test_live_speech_is_decoded_once() -> None:
    provider = _Provider()
    service = STTService(provider, Settings(stt_prompt="Sales call."))  # type: ignore[arg-type]
    await service.transcribe_samples(np.zeros(1600, dtype=np.float32))
    assert provider.options.fallback is False


@pytest.mark.parametrize(
    ("text", "invented"),
    [
        ("Thank you for watching and don't forget to subscribe for more videos like this one.", True),
        ("Thanks for watching!", True),
        ("Please subscribe to my channel.", True),
        ("Subtitles by the Amara.org community", True),
        ("Thank you, I want to watch the car first.", False),
        ("Can you send me more videos of the Breeze?", False),
        ("What is the price?", False),
    ],
)
def test_sentences_whisper_invents_from_noise_are_recognised(text: str, invented: bool) -> None:
    from app.stt.providers.faster_whisper_provider import _invented

    assert _invented(text) is invented


@pytest.mark.anyio
async def test_by_default_only_the_product_names_are_given() -> None:
    """A sales sentence in the prompt was copied into noisy speech ("... what is the price?")."""
    provider = _Provider()
    service = STTService(provider, Settings())  # type: ignore[arg-type]

    async def names() -> list[str]:
        return ["Demo Motors Breeze 1.0 Hatchback 2026", "Demo Motors Metro 1.3 Sedan 2026"]

    service.vocabulary = names
    await service.transcribe_samples(np.zeros(1600, dtype=np.float32))
    assert provider.options.prompt == "Our products: Demo Motors, Breeze 1.0 Hatchback, Metro 1.3 Sedan."
