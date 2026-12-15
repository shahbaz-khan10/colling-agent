"""Download a faster-whisper model on purpose (the app never does this itself).

Usage (from the backend folder):
    python -m app.stt.download            # the model in STT_MODEL
    python -m app.stt.download small.en   # a specific model
    python -m app.stt.download --list     # model names

Models go to STT_MODEL_DIR (default: <repo>/models/stt). Approximate sizes:
tiny 75 MB, base 145 MB, small 485 MB, medium 1.5 GB, large-v3 3.1 GB.
"""

from __future__ import annotations

import os
import sys


def main(argv: list[str]) -> int:
    # Settings need SECRET_KEY/DATABASE_URL; they are irrelevant here, so only
    # the STT fields are read, with defaults if the environment is incomplete.
    from faster_whisper.utils import available_models, download_model

    if "--list" in argv:
        print("\n".join(available_models()))
        return 0

    try:
        from app.core.config import get_settings

        settings = get_settings()
        default_model, model_dir = settings.stt_model, settings.stt_model_path
    except Exception:  # noqa: BLE001
        from pathlib import Path

        default_model = os.environ.get("STT_MODEL", "small")
        raw = os.environ.get("STT_MODEL_DIR", "models/stt")
        model_dir = Path(raw) if Path(raw).is_absolute() else Path(__file__).resolve().parents[3] / raw

    model = next((a for a in argv if not a.startswith("-")), default_model)
    model_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading speech model '{model}' into {model_dir} ...")
    try:
        path = download_model(model, cache_dir=str(model_dir))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Done: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
