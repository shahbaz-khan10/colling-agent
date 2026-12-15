"""CosyVoice 3 provider — prepared alternative, not installed in this phase.

The official CosyVoice 3 (FunAudioLLM/CosyVoice, model
`FunAudioLLM/Fun-CosyVoice3-0.5B-2512`) is not published on PyPI; it is
installed from its Git repository with its own pinned dependencies (the
`cosyvoice` package on PyPI is an unrelated third-party build). It was not
installed here because of disk space, so this provider only reports its
status honestly. Implementing `ensure_ready` / `synthesize_sync` with the
official `CosyVoice3` class, and listing only voices verified on that model,
is all that is needed to switch with TTS_PROVIDER=cosyvoice3.
"""

from __future__ import annotations

from pathlib import Path

from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSModelNotAvailableError,
    TTSModelStatus,
    TTSProvider,
    VoiceControls,
    VoiceProfile,
)

INSTALL_HINT = (
    "CosyVoice 3 is not installed. Install the official FunAudioLLM/CosyVoice repository "
    "and download FunAudioLLM/Fun-CosyVoice3-0.5B-2512 into TTS_MODEL_DIR, then implement "
    "the provider (see app/tts/providers/cosyvoice_provider.py). Use TTS_PROVIDER=qwen3 meanwhile."
)


class CosyVoice3Provider(TTSProvider):
    name = "cosyvoice3"
    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, *, model: str, model_path: Path, device: str) -> None:
        self.model_name = model
        self.model_path = model_path
        self.device_requested = device

    async def status(self) -> TTSModelStatus:
        return TTSModelStatus(
            provider=self.name,
            model=self.model_name,
            model_available=False,
            model_loaded=False,
            device_requested=self.device_requested,
            device=None,
            dtype=None,
            native_sample_rate=None,
            message=INSTALL_HINT,
        )

    def voices(self) -> list[VoiceProfile]:
        return []  # nothing is exposed until verified on the real model

    async def ensure_ready(self) -> None:
        raise TTSModelNotAvailableError(INSTALL_HINT)

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        raise TTSModelNotAvailableError(INSTALL_HINT)
