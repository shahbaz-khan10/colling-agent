"""OmniVoice (k2-fsa, Apache-2.0): the local Urdu voice "Ali", spoken by tools/omnivoice_server.py.

OmniVoice needs transformers 5.x and this backend runs on 4.x, so the model lives in its own
process on this computer; this provider sends it the sentence in Urdu script and gets WAV back.
The server keeps one fixed voice prompt, so every sentence has the same speaker.

The text goes in Urdu script with the English words and the numbers in Urdu letters too
("budget" -> "بجٹ", "25" -> "پچیس"): the model reads Urdu script only, and a Latin word in the
middle of an Urdu sentence comes out garbled.
"""

from __future__ import annotations

import io

import httpx

from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSCancelledError,
    TTSModelNotAvailableError,
    TTSModelStatus,
    TTSProvider,
    TTSSynthesisError,
    TTSTimeoutError,
    VoiceControls,
    VoiceProfile,
)
from app.tts.urdu_script import to_urdu_script


class OmniVoiceUrduProvider(TTSProvider):
    name = "omnivoice"
    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, *, url: str, timeout_s: float = 20.0, client: httpx.Client | None = None) -> None:
        self.model_name = "OmniVoice (local, voice: Ali)"
        self.device = "local server"
        self._url = url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_s)

    def available(self) -> bool:
        try:
            return self._client.get(f"{self._url}/health", timeout=2.0).status_code == 200
        except httpx.HTTPError:
            return False

    async def status(self) -> TTSModelStatus:
        ok = self.available()
        return TTSModelStatus(
            provider=self.name, model=self.model_name, model_available=ok, model_loaded=ok,
            device_requested="local server", device="local server" if ok else None, dtype=None,
            native_sample_rate=24_000,
            message=None if ok else f"The OmniVoice server does not answer at {self._url} (tools/omnivoice_server.py).",
        )

    def voices(self) -> list[VoiceProfile]:
        return [VoiceProfile(id="ali", label="Ali (Pakistani Urdu, male)", provider_voice="ali", language="ur",
                             accent="unspecified", gender="male", description="OmniVoice, one fixed voice")]

    async def ensure_ready(self) -> None:
        if not self.available():
            raise TTSModelNotAvailableError(f"The OmniVoice server does not answer at {self._url}.")

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise TTSCancelledError("Speech was cancelled.")
        try:
            response = self._client.post(f"{self._url}/tts", json={"text": to_urdu_script(text, english_in_urdu=True)})
        except httpx.TimeoutException as exc:
            raise TTSTimeoutError("The OmniVoice server did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise TTSSynthesisError(f"The OmniVoice server cannot be reached: {type(exc).__name__}.") from exc
        if response.status_code != 200 or not response.content:
            raise TTSSynthesisError(f"The OmniVoice server failed (HTTP {response.status_code}).")
        import soundfile as sf

        samples, rate = sf.read(io.BytesIO(response.content), dtype="float32")
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.mean(axis=1)
        return RawAudio(samples=samples, sample_rate=rate)

    async def aclose(self) -> None:
        self._client.close()
