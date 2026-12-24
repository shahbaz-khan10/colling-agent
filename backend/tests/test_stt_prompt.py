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
