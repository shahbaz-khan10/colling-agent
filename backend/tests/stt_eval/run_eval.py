"""Benchmarks one Whisper model on the evaluation set (T06).

It uses the production transcription code (FasterWhisperProvider._transcribe_array, with its
silence and invented-sentence filters) and the production speech prompt (STT_PROMPT plus the
compact product names from the catalogue), with the options a live call uses. One model per run:
several large models must never be loaded on the 8 GB GPU at the same time.

Run from backend/:
  .venv/Scripts/python.exe -m tests.stt_eval.run_eval --model small --configs prod,noprompt,novad

Reports word error rate (WER) per audio condition, invented text on clips without speech,
latency, and GPU memory (nvidia-smi, the whole card: other programs count too).
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import soundfile as sf

from app.core.config import get_settings
from app.stt.providers.base import TranscriptionOptions
from app.stt.providers.faster_whisper_provider import FasterWhisperProvider, register_pip_cuda_libraries
from app.stt.service import compact_names
from tests.stt_eval.wer import normalize, wer

HERE = Path(__file__).parent

# Words that must survive for the reply to make sense (the examples from the complaint).
KEY_WORDS = {
    "honda": ["honda"], "stop": ["stop", "calling"], "person": ["person"], "ferrari": ["ferrari"],
    "breeze": ["breeze"], "metro": ["metro"], "trek": ["trek"], "tomorrow": ["tomorrow"],
    "price": ["price"], "interested": ["interested"], "notinterested": ["not", "interested"],
}


def gpu_used_mib() -> int:
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True
    )
    return int(out.stdout.strip().splitlines()[0])


def product_names() -> list[str]:
    out = subprocess.run(
        ["docker", "exec", "ai-sales-calling-agent-postgres-1", "sh", "-c",
         'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select name from products order by name"'],
        capture_output=True, text=True,
    )
    return [n for n in out.stdout.splitlines() if n.strip()]


def model_path(name: str) -> str:
    root = get_settings().stt_model_path
    plain = root / name
    if (plain / "model.bin").is_file():
        return str(plain)
    from faster_whisper.utils import download_model

    return download_model(name, cache_dir=str(root), local_files_only=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--compute-type", default="int8")
    ap.add_argument("--configs", default="prod")
    ap.add_argument("--set", default=str(HERE / "audio" / "manifest.json"))
    ap.add_argument("--language", default="en")
    args = ap.parse_args()

    s = get_settings()
    manifest = json.loads(Path(args.set).read_text(encoding="utf-8"))
    base_dir = Path(args.set).parent
    clips = [(c, sf.read(base_dir / c["file"], dtype="float32")[0]) for c in manifest]
    names = product_names()
    prompt = f"{s.stt_prompt.strip()} Our products: {', '.join(compact_names(names))}."[:900] if names else s.stt_prompt

    register_pip_cuda_libraries()  # as the backend does
    before = gpu_used_mib()
    from faster_whisper import WhisperModel

    started = time.perf_counter()
    model = WhisperModel(model_path(args.model), device="cuda", compute_type=args.compute_type)
    load_s = time.perf_counter() - started
    provider = FasterWhisperProvider(
        model=args.model, model_dir=s.stt_model_path, device="cuda", compute_type=args.compute_type
    )
    provider._model, provider._device = model, "cuda"
    loaded = gpu_used_mib()

    peak = [loaded]
    running = [True]

    def watch() -> None:
        while running[0]:
            peak[0] = max(peak[0], gpu_used_mib())
            time.sleep(0.25)

    threading.Thread(target=watch, daemon=True).start()

    base = TranscriptionOptions(language=args.language or None, beam_size=s.stt_beam_size, vad_filter=True,
                                prompt=prompt, fallback=False)
    configs = {
        "prod": base,
        "noprompt": replace(base, prompt=None),
        "novad": replace(base, vad_filter=False),
        "noprompt_novad": replace(base, prompt=None, vad_filter=False),
        "beam1": replace(base, beam_size=1),
        # Only the product names, without the long sales sentence.
        "names": replace(base, prompt=f"Our products: {', '.join(compact_names(names))}." if names else None),
    }
    provider._transcribe_array(clips[0][1], base)  # warm-up, not measured

    report: dict[str, Any] = {
        "model": args.model, "compute_type": args.compute_type, "load_s": round(load_s, 1),
        "gpu_before_mib": before, "gpu_loaded_mib": loaded, "model_mib": loaded - before, "configs": {},
    }
    for name in args.configs.split(","):
        options = configs[name]
        rows = []
        for clip, audio in clips:
            t = time.perf_counter()
            result = provider._transcribe_array(audio, options)
            ms = (time.perf_counter() - t) * 1000
            errors, words = wer(clip["reference"], result.text)
            segs = result.segments
            rows.append({
                "id": clip["id"], "condition": clip["condition"], "voice": clip["voice"],
                "reference": clip["reference"], "heard": result.text, "errors": errors, "words": words,
                "ms": round(ms, 1),
                "min_logprob": min((x.avg_logprob for x in segs if x.avg_logprob is not None), default=None),
                "max_no_speech": max((x.no_speech_prob for x in segs if x.no_speech_prob is not None), default=None),
                "low_confidence": any(x.low_confidence for x in segs),
            })
        speech = [r for r in rows if r["words"]]
        silent = [r for r in rows if not r["words"]]

        def wer_of(rs: list[dict[str, Any]]) -> float | None:
            w = sum(r["words"] for r in rs)
            return round(100 * sum(r["errors"] for r in rs) / w, 1) if w else None

        by_condition = {c: wer_of([r for r in speech if r["condition"] == c])
                        for c in sorted({r["condition"] for r in speech})}
        by_condition["tel8_speed"] = wer_of([r for r in speech if r["voice"].startswith("aiden_")])
        key_total = key_ok = 0
        for r in speech:
            sid = r["id"].split("_")[-2] if r["voice"].startswith("aiden_") else r["id"].split("_")[1]
            for word in KEY_WORDS.get(sid, []):
                key_total += 1
                key_ok += word in normalize(r["heard"])
        latencies = sorted(r["ms"] for r in speech)
        summary = {
            "wer_all": wer_of(speech),
            "wer_by_condition": by_condition,
            "sentences_exact": f"{sum(1 for r in speech if r['errors'] == 0)}/{len(speech)}",
            "key_words_kept": f"{key_ok}/{key_total}",
            "empty_on_speech": sum(1 for r in speech if not r["heard"].strip()),
            "invented_on_no_speech": f"{sum(1 for r in silent if r['heard'].strip())}/{len(silent)}",
            "invented_examples": [r["heard"] for r in silent if r["heard"].strip()][:5],
            "latency_ms_mean": round(statistics.mean(latencies), 1),
            "latency_ms_p50": latencies[len(latencies) // 2],
            "latency_ms_p90": latencies[int(len(latencies) * 0.9)],
        }
        report["configs"][name] = {"summary": summary, "rows": rows}
        print(json.dumps({"model": args.model, "config": name, **summary}), flush=True)
    running[0] = False
    report["gpu_peak_mib"] = peak[0]
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / f"{args.model}_{args.compute_type}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "configs"}), flush=True)


if __name__ == "__main__":
    main()
