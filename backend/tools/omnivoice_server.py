"""A small local server for the OmniVoice Urdu voice ("Ali").

OmniVoice needs transformers 5.x and the backend runs on 4.x (Qwen3-TTS), so it runs in its own
process with its own packages, and the backend asks it for speech over HTTP on this computer
(app.tts.providers.omnivoice_provider).

One fixed voice: the reference recording and its transcript are read once at start, and the
same voice prompt is used for every sentence, so the speaker never changes. Speed, the number of
steps and the language are fixed here too.

Run (OmniVoice and transformers 5 installed in a separate folder, see docs):
    set PYTHONPATH=C:\\Users\\<you>\\AppData\\Local\\urdu-tts-test\\pkgs
    set USE_HUB_KERNELS=0
    set HF_HUB_OFFLINE=1
    .venv\\Scripts\\python.exe tools\\omnivoice_server.py

API:
    GET  /health           {"ok": true, "voice": "ali", "device": "cuda:0"}
    POST /tts {"text": "<Urdu script>"}  ->  audio/wav (24 kHz, 16-bit, mono)
Listens on 127.0.0.1 only: nothing outside this computer can reach it.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_DEFAULT_REF = _REPO / "models" / "tts" / "omnivoice" / "ali_reference.wav"
_MAX_CHARS = 600

logger = logging.getLogger("omnivoice_server")


class Voice:
    """The model and the one voice prompt; one sentence at a time (the GPU is shared)."""

    def __init__(self, args: argparse.Namespace) -> None:
        import torch
        from omnivoice import OmniVoice

        device = args.device if args.device != "auto" else ("cuda:0" if torch.cuda.is_available() else "cpu")
        dtype = torch.float16 if device.startswith("cuda") else torch.float32
        started = time.perf_counter()
        self.model = OmniVoice.from_pretrained(args.model, device_map=device, dtype=dtype)
        ref_text = Path(args.ref_text or Path(args.ref_audio).with_suffix(".txt")).read_text(encoding="utf-8").strip()
        self.prompt = self.model.create_voice_clone_prompt(ref_audio=str(args.ref_audio), ref_text=ref_text)
        self.device, self.steps, self.speed, self.language = device, args.steps, args.speed, args.language
        self.lock = threading.Lock()
        logger.warning("OmniVoice ready on %s in %.0f s", device, time.perf_counter() - started)
        self.say("ٹھیک ہے۔")  # the first sentence is slow (kernels warm up): not during a call

    def say(self, text: str) -> bytes:
        import soundfile as sf

        with self.lock:
            audio = self.model.generate(
                text=text, language=self.language, voice_clone_prompt=self.prompt, num_step=self.steps, speed=self.speed
            )[0]
        buf = io.BytesIO()
        sf.write(buf, audio, 24_000, format="WAV", subtype="PCM_16")
        return buf.getvalue()


def _handler(voice: Voice) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, body: dict[str, object]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            if self.path == "/health":
                self._json(200, {"ok": True, "voice": "ali", "device": voice.device, "steps": voice.steps})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/tts":
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                text = str(json.loads(self.rfile.read(length) or b"{}").get("text") or "").strip()
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"error": "send JSON: {\"text\": \"...\"}"})
                return
            if not text or len(text) > _MAX_CHARS:
                self._json(400, {"error": f"text must be 1..{_MAX_CHARS} characters"})
                return
            started = time.perf_counter()
            try:
                wav = voice.say(text)
            except Exception as exc:  # noqa: BLE001 - report it, keep serving
                logger.exception("OmniVoice failed")
                self._json(500, {"error": type(exc).__name__})
                return
            logger.warning("said %d chars in %.2f s", len(text), time.perf_counter() - started)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav)))
            self.end_headers()
            self.wfile.write(wav)

        def log_message(self, *_: object) -> None:  # quiet: one line per sentence is logged above
            return

    return Handler


def main() -> None:
    p = argparse.ArgumentParser(description="Local OmniVoice Urdu voice server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--model", default="k2-fsa/OmniVoice")
    p.add_argument("--ref-audio", default=str(_DEFAULT_REF))
    p.add_argument("--ref-text", default=None, help="Transcript of the reference (default: the .txt beside it)")
    p.add_argument("--device", default="auto")
    p.add_argument("--steps", type=int, default=16, help="16: ~1.5 s a sentence on an RTX 3050; 32: better, ~3 s")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--language", default="ur")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    voice = Voice(args)
    server = ThreadingHTTPServer((args.host, args.port), _handler(voice))
    logger.warning("Listening on http://%s:%d", args.host, args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
