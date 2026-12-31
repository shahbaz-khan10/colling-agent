"""Azure AI Speech: Pakistani Urdu neural voices (ur-PK-AsadNeural, ur-PK-UzmaNeural) for
calls in Roman Urdu.

No local model speaks Urdu the way a Pakistani person does; these voices do. The Roman Urdu
reply is written in Urdu script first (app.tts.urdu_script), which these voices read
correctly; English words stay English.

This is a cloud service: the text John says (which can include the customer's name) is sent
to Microsoft. Azure's free tier (F0) gives 500,000 characters a month; above that it is paid.
Needs AZURE_SPEECH_KEY and AZURE_SPEECH_REGION (set by the owner; never logged).
"""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

import httpx

from app.tts.providers.base import (
    RawAudio,
    SynthesisOptions,
    TTSBusyError,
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

SAMPLE_RATE = 24_000
_FORMAT = "riff-24khz-16bit-mono-pcm"
_VOICES = {
    "ur-PK-AsadNeural": ("Asad (Pakistani Urdu, male)", "male"),
    "ur-PK-UzmaNeural": ("Uzma (Pakistani Urdu, female)", "female"),
}
NOT_CONFIGURED = "Azure Speech is not set up: set AZURE_SPEECH_KEY and AZURE_SPEECH_REGION."


class AzureUrduProvider(TTSProvider):
    name = "azure"
    controls = VoiceControls(speed=False, pitch=False, expressiveness=False, streaming=False)

    def __init__(self, *, key: str | None, region: str, timeout_s: float = 15.0, client: httpx.Client | None = None) -> None:
        self.model_name = "Azure Neural TTS (ur-PK)"
        self.device = "cloud"
        self._key = key or None
        self._region = region.strip().lower()
        self._timeout = timeout_s
        self._client = client

    def available(self) -> bool:
        return bool(self._key and self._region)

    @property
    def url(self) -> str:
        return f"https://{self._region}.tts.speech.microsoft.com/cognitiveservices/v1"

    async def status(self) -> TTSModelStatus:
        ok = self.available()
        return TTSModelStatus(
            provider=self.name,
            model=self.model_name,
            model_available=ok,
            model_loaded=ok,
            device_requested="cloud",
            device="cloud" if ok else None,
            dtype=None,
            native_sample_rate=SAMPLE_RATE,
            message=None if ok else NOT_CONFIGURED,
        )

    def voices(self) -> list[VoiceProfile]:
        return [
            VoiceProfile(id=vid.lower(), label=label, provider_voice=vid, language="ur", accent="unspecified",
                         gender=gender, description="Azure neural voice, Pakistani Urdu")
            for vid, (label, gender) in _VOICES.items()
        ]

    async def ensure_ready(self) -> None:
        if not self.available():
            raise TTSModelNotAvailableError(NOT_CONFIGURED)

    @staticmethod
    def ssml(text: str, voice: str) -> str:
        return (f"<speak version='1.0' xml:lang='ur-PK'><voice name='{voice}'>"
                f"{escape(to_urdu_script(text))}</voice></speak>")

    def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
        if not self.available():
            raise TTSModelNotAvailableError(NOT_CONFIGURED)
        if options.cancel_event is not None and options.cancel_event.is_set():
            raise TTSCancelledError("Speech was cancelled.")
        headers = {
            "Ocp-Apim-Subscription-Key": self._key or "",
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": _FORMAT,
            "User-Agent": "sales-agent-tts",
        }
        body = self.ssml(text, options.voice.provider_voice).encode("utf-8")
        client = self._client or httpx.Client(timeout=self._timeout)
        try:
            response = client.post(self.url, content=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise TTSTimeoutError("Azure Speech did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise TTSSynthesisError(f"Azure Speech could not be reached: {type(exc).__name__}.") from exc
        finally:
            if self._client is None:
                client.close()
        if response.status_code == 429:
            raise TTSBusyError("Azure Speech is busy (rate limit). Try again shortly.")
        if response.status_code in (401, 403):
            raise TTSModelNotAvailableError("Azure Speech refused the key: check AZURE_SPEECH_KEY and AZURE_SPEECH_REGION.")
        if response.status_code != 200 or not response.content:
            raise TTSSynthesisError(f"Azure Speech failed with status {response.status_code}.")
        import soundfile as sf

        samples, rate = sf.read(io.BytesIO(response.content), dtype="float32")
        return RawAudio(samples=samples, sample_rate=rate)
