"""Microsoft Edge's online voices (the edge-tts package): the same Pakistani Urdu neural
voices as Azure (ur-PK-AsadNeural, ur-PK-UzmaNeural), free and without a key or card.

Limits, honestly: this is the service behind the Edge browser's "Read aloud", not an API
Microsoft offers for products. It can slow down, refuse (rate limits) or change without
notice, and its terms do not promise commercial use; the official route is Azure
(app.tts.providers.azure_provider). Text John says (which can include the customer's name) is
sent to Microsoft. Use it while testing, and keep a local voice behind it (see
FallbackProvider): a sentence it cannot make is spoken by the backup voice, so a call is never
silent.
"""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Any

from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSCancelledError,
    TTSError,
    TTSModelNotAvailableError,
    TTSModelStatus,
    TTSProvider,
    TTSSynthesisError,
    TTSTimeoutError,
    VoiceControls,
    VoiceProfile,
)
from app.tts.urdu_script import to_urdu_script

logger = logging.getLogger("app.tts")

_VOICES = {
    "ur-PK-AsadNeural": ("Asad (Pakistani Urdu, male)", "male"),
    "ur-PK-UzmaNeural": ("Uzma (Pakistani Urdu, female)", "female"),
}


class EdgeUrduProvider(TTSProvider):
    name = "edge"
    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, *, timeout_s: float = 12.0) -> None:
        self.model_name = "Edge online voices (ur-PK)"
        self.device = "cloud"
        self._timeout = timeout_s

    def available(self) -> bool:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False
        return True

    async def status(self) -> TTSModelStatus:
        ok = self.available()
        return TTSModelStatus(
            provider=self.name, model=self.model_name, model_available=ok, model_loaded=ok,
            device_requested="cloud", device="cloud" if ok else None, dtype=None, native_sample_rate=24_000,
            message=None if ok else "The edge-tts package is not installed.",
        )

    def voices(self) -> list[VoiceProfile]:
        return [
            VoiceProfile(id=vid.lower(), label=label, provider_voice=vid, language="ur", accent="unspecified",
                         gender=gender, description="Pakistani Urdu neural voice (Edge online voices)")
            for vid, (label, gender) in _VOICES.items()
        ]

    async def ensure_ready(self) -> None:
        if not self.available():
            raise TTSModelNotAvailableError("The edge-tts package is not installed.")

    async def _mp3(self, text: str, voice: str) -> bytes:
        import edge_tts

        audio = bytearray()
        async for chunk in edge_tts.Communicate(text, voice).stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
        return bytes(audio)

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise TTSCancelledError("Speech was cancelled.")
        try:
            mp3 = asyncio.run(asyncio.wait_for(self._mp3(to_urdu_script(text), options.voice.provider_voice), self._timeout))
        except TimeoutError as exc:
            raise TTSTimeoutError("The Edge voice did not answer in time.") from exc
        except Exception as exc:  # noqa: BLE001 - network, refusal, protocol change
            raise TTSSynthesisError(f"The Edge voice failed: {type(exc).__name__}.") from exc
        if not mp3:
            raise TTSSynthesisError("The Edge voice sent no audio.")
        import soundfile as sf

        samples, rate = sf.read(io.BytesIO(mp3), dtype="float32")
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.mean(axis=1)
        return RawAudio(samples=samples, sample_rate=rate)


class FallbackProvider(TTSProvider):
    """`primary`, and `backup` (with its own first voice) for any sentence the primary cannot make."""

    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, primary: TTSProvider, backup: TTSProvider) -> None:
        self.primary, self.backup = primary, backup
        self.name = f"{primary.name}+{backup.name}"
        self.model_name = getattr(primary, "model_name", primary.name)
        self.device = getattr(primary, "device", None)
        self.fallbacks = 0

    async def status(self) -> TTSModelStatus:
        return await self.primary.status()

    def voices(self) -> list[VoiceProfile]:
        return self.primary.voices()

    async def ensure_ready(self) -> None:
        await self.primary.ensure_ready()
        try:
            await self.backup.ensure_ready()  # loaded now, so a fallback does not wait for it
        except TTSError:
            pass

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        try:
            return self.primary.synthesize_sync(text, options)
        except TTSCancelledError:
            raise
        except TTSError as exc:
            self.fallbacks += 1
            logger.warning("Urdu voice failed, the backup voice speaks", extra={"error": exc.message, "backup": self.backup.name})
            voice: Any = self.backup.voices()[0]
            return self.backup.synthesize_sync(text, SynthesisOptions(voice, voice.language, cancel_event=options.cancel_event))

    async def aclose(self) -> None:
        await self.primary.aclose()
        await self.backup.aclose()
