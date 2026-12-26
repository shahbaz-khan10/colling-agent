"""Builds the synthetic speech-recognition evaluation set (T06).

Every sentence in sentences.json is spoken by four local voices:
- the backend's Qwen3-TTS voices aiden and ryan (via the running backend's /tts/synthesize);
- the Windows voices David and Zira.

Each clip is then heard the way a phone call delivers it:
- clean16: 16 kHz wideband (what a G.722 softphone sends);
- tel8: 8 kHz G.711 A-law, upsampled to 16 kHz again (what MicroSIP with PCMA/PCMU sends today,
  and what any call over a telephone trunk sends);
- tel8_noise: tel8 with background babble and hiss at about 10 dB SNR;
- tel8_quiet: tel8 at a low level (-34 dBFS RMS, a far-away or soft-spoken caller).

Two speed variants (aiden at 0.85x and 1.2x) and a set of clips without any speech (silence,
line hiss, room noise, clicks, breathing) are added; their correct transcription is empty.

Limits, stated plainly: these are synthetic American-accented voices. They test the pipeline,
the models and the filters, not a Pakistani accent: for that, record consented real calls
(see README.md, "Real recordings").

Run from backend/:  .venv/Scripts/python.exe -m tests.stt_eval.build_set --token-file <file>
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt

HERE = Path(__file__).parent
RATE = 16_000
RNG = np.random.default_rng(20261226)


# --- telephone simulation ---------------------------------------------------------------------


def alaw_roundtrip(x: np.ndarray) -> np.ndarray:
    """G.711 A-law encode + decode (8-bit companding, as on every narrowband phone call)."""
    a = 87.6
    x = np.clip(x, -1.0, 1.0)
    ax = np.abs(x)
    y = np.where(ax < 1 / a, a * ax / (1 + np.log(a)), (1 + np.log(np.maximum(a * ax, 1e-12))) / (1 + np.log(a)))
    q = np.round(y * 127) / 127  # 7 bits + sign
    out = np.where(q < 1 / (1 + np.log(a)), q * (1 + np.log(a)) / a, np.exp(q * (1 + np.log(a)) - 1) / a)
    return (np.sign(x) * out).astype(np.float32)


def narrowband(x16: np.ndarray) -> np.ndarray:
    """16 kHz -> 300-3400 Hz phone band at 8 kHz, A-law, back to 16 kHz like Asterisk's slin16."""
    x8 = resample_poly(x16, 1, 2)
    sos = butter(4, [300, 3400], btype="bandpass", fs=8000, output="sos")
    x8 = sosfilt(sos, x8)
    x8 = alaw_roundtrip(x8.astype(np.float32))
    return resample_poly(x8, 2, 1).astype(np.float32)


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x)) + 1e-12))


def set_level(x: np.ndarray, dbfs: float) -> np.ndarray:
    return (x * (10 ** (dbfs / 20) / rms(x))).astype(np.float32)


def pink(n: int) -> np.ndarray:
    white = RNG.standard_normal(n)
    spectrum = np.fft.rfft(white)
    spectrum /= np.sqrt(np.arange(1, len(spectrum) + 1))
    p = np.fft.irfft(spectrum, n)
    return (p / (np.max(np.abs(p)) + 1e-9)).astype(np.float32)


def pad(x: np.ndarray, before_s: float = 0.3, after_s: float = 0.35) -> np.ndarray:
    """The engine hands Whisper ~300 ms of audio before the speech and a little after it."""
    return np.concatenate([np.zeros(int(before_s * RATE), np.float32), x, np.zeros(int(after_s * RATE), np.float32)])


# --- voices --------------------------------------------------------------------------------------


def qwen_voice(api: str, token: str, voice: str, text: str, speed: float = 1.0) -> np.ndarray:
    r = httpx.post(
        f"{api}/api/v1/tts/synthesize",
        json={"text": text, "voice": voice, "speed": speed, "format": "wav", "sample_rate": RATE, "response": "audio"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=120,
    )
    r.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(r.content)
    audio, rate = sf.read(f.name, dtype="float32")
    Path(f.name).unlink(missing_ok=True)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio if rate == RATE else resample_poly(audio, RATE, rate).astype(np.float32)


def windows_voices(jobs: list[tuple[str, str, Path]]) -> None:
    """[(voice name, text, out.wav)] spoken by System.Speech at 16 kHz mono."""
    spec = Path(tempfile.mkdtemp()) / "jobs.json"
    spec.write_text(json.dumps([{"voice": v, "text": t, "out": str(o)} for v, t, o in jobs]), encoding="utf-8")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        f"$jobs = Get-Content -Raw -Encoding UTF8 '{spec}' | ConvertFrom-Json;"
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono);"
        "foreach ($j in $jobs) { $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SelectVoice($j.voice);"
        " $s.SetOutputToWaveFile($j.out, $fmt); $s.Speak($j.text); $s.Dispose() }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)


# --- the set -----------------------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--token-file", required=True, help="file holding a login token for the backend")
    ap.add_argument("--out", default=str(HERE / "audio"))
    args = ap.parse_args()
    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    token = Path(args.token_file).read_text().strip()
    sentences = json.loads((HERE / "sentences.json").read_text(encoding="utf-8"))["sentences"]

    raw: dict[tuple[str, str], np.ndarray] = {}
    for s in sentences:
        for voice in ("aiden", "ryan"):
            raw[(voice, s["id"])] = qwen_voice(args.api, token, voice, s["text"])
        for speed, tag in ((0.85, "aiden_slow"), (1.2, "aiden_fast")):
            raw[(tag, s["id"])] = qwen_voice(args.api, token, "aiden", s["text"], speed)
    jobs = []
    for s in sentences:
        for voice, tag in (("Microsoft David Desktop", "david"), ("Microsoft Zira Desktop", "zira")):
            jobs.append((voice, s["text"], out / "raw" / f"{tag}_{s['id']}.wav"))
    windows_voices(jobs)
    for _, _, path in jobs:
        tag, sid = path.stem.split("_", 1)
        audio, rate = sf.read(path, dtype="float32")
        raw[(tag, sid)] = audio if rate == RATE else resample_poly(audio, RATE, rate).astype(np.float32)

    # Speech for the babble: other sentences, other voices.
    babble_pool = [set_level(a, -20) for a in raw.values()]

    def babble(n: int) -> np.ndarray:
        mix = np.zeros(n, np.float32)
        for _ in range(3):
            a = babble_pool[int(RNG.integers(len(babble_pool)))]
            reps = np.tile(a, n // len(a) + 1)[:n]
            mix += np.roll(reps, int(RNG.integers(n)))
        return mix

    manifest = []
    text = {s["id"]: s["text"] for s in sentences}

    def add(cid: str, audio: np.ndarray, ref: str, voice: str, condition: str) -> None:
        path = out / f"{cid}.wav"
        sf.write(path, np.clip(audio, -1, 1), RATE, subtype="PCM_16")
        manifest.append({"id": cid, "file": path.name, "reference": ref, "voice": voice, "condition": condition})

    for (voice, sid), audio in raw.items():
        speech = pad(set_level(audio, -20))  # a normal speaking level
        if voice.startswith("aiden_"):
            add(f"{voice}_{sid}_tel8", narrowband(speech), text[sid], voice, "tel8")
            continue
        add(f"{voice}_{sid}_clean16", speech, text[sid], voice, "clean16")
        add(f"{voice}_{sid}_tel8", narrowband(speech), text[sid], voice, "tel8")
        noise = set_level(babble(len(speech)), -32) + set_level(pink(len(speech)), -40)
        add(f"{voice}_{sid}_tel8_noise", narrowband(speech + noise), text[sid], voice, "tel8_noise")
        add(f"{voice}_{sid}_tel8_quiet", narrowband(set_level(speech, -34)), text[sid], voice, "tel8_quiet")

    # Clips without speech: the right answer is nothing at all.
    n = int(2.0 * RATE)
    clicks = np.zeros(n, np.float32)
    for at in RNG.integers(0, n - 200, 6):
        clicks[at : at + 120] = RNG.standard_normal(120).astype(np.float32) * 0.3
    breath = sosfilt(butter(2, 900, fs=RATE, output="sos"), RNG.standard_normal(n)).astype(np.float32)
    breath *= np.abs(np.sin(np.linspace(0, 3 * np.pi, n))).astype(np.float32)
    silent = {
        "digital_silence": np.zeros(n, np.float32),
        "line_hiss": set_level(RNG.standard_normal(n).astype(np.float32), -55),
        "pink_noise": set_level(pink(n), -42),
        "room_babble_far": set_level(babble(n), -45),
        "clicks": clicks,
        "breathing": set_level(breath, -38),
        "hum_50hz": set_level(np.sin(2 * np.pi * 50 * np.arange(n) / RATE).astype(np.float32), -40),
        "keyboard_and_hiss": clicks * 0.4 + set_level(RNG.standard_normal(n).astype(np.float32), -50),
    }
    for name, audio in silent.items():
        add(f"nospeech_{name}_tel8", narrowband(audio), "", "none", "no_speech")

    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"{len(manifest)} clips written to {out}")


if __name__ == "__main__":
    main()
