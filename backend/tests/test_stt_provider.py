"""faster-whisper provider: model availability and errors, without loading a real model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.stt.providers.base import (
    STTModelLoadError,
    STTModelNotAvailableError,
    STTTranscriptionError,
    TranscriptionOptions,
)
from app.stt.providers.faster_whisper_provider import FasterWhisperProvider, download_command

pytestmark = pytest.mark.anyio


def _provider(tmp_path: Path, model: str = "small", device: str = "cpu") -> FasterWhisperProvider:
    return FasterWhisperProvider(model=model, model_dir=tmp_path / "models", device=device, compute_type="int8")


def _fake_model_dir(tmp_path: Path) -> Path:
    d = tmp_path / "my-model"
    d.mkdir()
    (d / "model.bin").write_bytes(b"\x00")
    return d


async def test_missing_model_is_reported_not_downloaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    import faster_whisper.utils as fw_utils

    real = fw_utils.download_model

    def spy(*args: Any, **kwargs: Any) -> str:
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(fw_utils, "download_model", spy)
    provider = _provider(tmp_path)

    status = await provider.status()

    assert status.model_available is False and status.ready is False and status.model_loaded is False
    assert download_command("small") in (status.message or "")
    assert calls and all(c.get("local_files_only") is True for c in calls)  # never downloads
    assert not any((tmp_path / "models").rglob("*.bin"))


async def test_ensure_ready_raises_clear_error_when_missing(tmp_path: Path) -> None:
    with pytest.raises(STTModelNotAvailableError) as exc:
        await _provider(tmp_path).ensure_ready()
    assert "python -m app.stt.download small" in exc.value.message
    assert exc.value.status_code == 503


async def test_unknown_model_name_is_reported(tmp_path: Path) -> None:
    status = await _provider(tmp_path, model="not-a-model").status()
    assert status.model_available is False
    assert "not-a-model" in (status.message or "")


async def test_local_model_directory_counts_as_available(tmp_path: Path) -> None:
    status = await _provider(tmp_path, model=str(_fake_model_dir(tmp_path))).status()
    assert status.model_available is True and status.ready is True
    assert status.model_path is None  # filesystem paths are not exposed


async def test_directory_without_model_file_is_not_available(tmp_path: Path) -> None:
    (tmp_path / "empty-model").mkdir()
    status = await _provider(tmp_path, model=str(tmp_path / "empty-model")).status()
    assert status.model_available is False


async def test_load_failure_is_reported_and_not_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider(tmp_path, model=str(_fake_model_dir(tmp_path)))

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("bad model file")

    monkeypatch.setattr(provider, "_load_sync", boom)
    with pytest.raises(STTModelLoadError):
        await provider.ensure_ready()
    status = await provider.status()
    assert status.model_available is True and status.ready is False
    assert "bad model file" in (status.load_error or "")


async def test_auto_device_falls_back_to_cpu_when_gpu_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import ctranslate2

    provider = _provider(tmp_path, model=str(_fake_model_dir(tmp_path)), device="auto")
    loads: list[str] = []

    def load(_path: Path, device: str, _ct: str) -> object:
        loads.append(device)
        return object()

    def warm_up(_model: object) -> None:
        if loads[-1] == "cuda":
            raise RuntimeError("Library cublas64_12.dll is not found")

    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    monkeypatch.setattr(provider, "_load_sync", load)
    monkeypatch.setattr(provider, "_warm_up_sync", warm_up)
    await provider.ensure_ready()
    assert loads == ["cuda", "cpu"]
    assert (await provider.status()).device == "cpu"


async def test_forced_cuda_does_not_silently_fall_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider(tmp_path, model=str(_fake_model_dir(tmp_path)), device="cuda")
    monkeypatch.setattr(provider, "_load_sync", lambda *_: object())

    def warm_up(_model: object) -> None:
        raise RuntimeError("Library cublas64_12.dll is not found")

    monkeypatch.setattr(provider, "_warm_up_sync", warm_up)
    with pytest.raises(STTModelLoadError) as exc:
        await provider.ensure_ready()
    assert "STT_DEVICE=cpu" in exc.value.message


async def test_transcription_error_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _provider(tmp_path, model=str(_fake_model_dir(tmp_path)))
    monkeypatch.setattr(provider, "_load_sync", lambda *_: object())

    def broken(*_: Any) -> Any:
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(provider, "_transcribe_sync", broken)
    with pytest.raises(STTTranscriptionError) as exc:
        await provider.transcribe(tmp_path / "x.wav", TranscriptionOptions("en", 5, True))
    assert "CUDA" not in exc.value.message  # internal details stay in the logs
    assert provider._semaphore._value == 1  # released after failure


async def test_supported_models_include_standard_sizes(tmp_path: Path) -> None:
    models = _provider(tmp_path).supported_models()
    assert {"tiny", "base", "small", "medium", "large-v3", "small.en"} <= set(models)


async def test_streaming_is_not_implemented_yet(tmp_path: Path) -> None:
    provider = _provider(tmp_path)
    assert provider.supports_streaming is False
    with pytest.raises(NotImplementedError):
        await provider.open_stream(TranscriptionOptions("en", 5, True))
