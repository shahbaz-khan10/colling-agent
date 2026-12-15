"""Download a Qwen3-TTS model on purpose (the app never does this itself).

Usage (from the backend folder):
    python -m app.tts.download                                   # TTS_MODEL
    python -m app.tts.download Qwen3-TTS-12Hz-0.6B-CustomVoice    # ~2.5 GB
    python -m app.tts.download Qwen3-TTS-12Hz-1.7B-CustomVoice    # ~4.5 GB

Files go to TTS_MODEL_DIR/<name> (default: <repo>/models/tts/<name>).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

KNOWN = {
    "Qwen3-TTS-12Hz-0.6B-CustomVoice": 2.5,
    "Qwen3-TTS-12Hz-1.7B-CustomVoice": 4.5,
}


def _target(name: str) -> Path:
    try:
        from app.core.config import get_settings

        base = get_settings().tts_model_path.parent
    except Exception:  # noqa: BLE001 - settings need SECRET_KEY etc.; irrelevant here
        raw = os.environ.get("TTS_MODEL_DIR", "models/tts")
        base = Path(raw) if Path(raw).is_absolute() else Path(__file__).resolve().parents[3] / raw
    return base / name


def main(argv: list[str]) -> int:
    from huggingface_hub import snapshot_download

    name = next((a for a in argv if not a.startswith("-")), None)
    if name is None:
        try:
            from app.core.config import get_settings

            name = get_settings().tts_model
        except Exception:  # noqa: BLE001
            name = os.environ.get("TTS_MODEL", "Qwen3-TTS-12Hz-0.6B-CustomVoice")
    if name not in KNOWN:
        print(f"Unknown model '{name}'. Supported: {', '.join(KNOWN)}", file=sys.stderr)
        return 2
    target = _target(name)
    target.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(target).free / 1e9
    need = KNOWN[name]
    print(f"Downloading Qwen/{name} (~{need} GB) into {target} ({free_gb:.1f} GB free) ...")
    if free_gb < need + 1:
        print(f"Error: not enough disk space (need about {need + 1:.1f} GB free).", file=sys.stderr)
        return 3
    snapshot_download(repo_id=f"Qwen/{name}", local_dir=str(target))
    print(f"Done: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
