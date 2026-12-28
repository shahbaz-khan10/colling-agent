"""Qwen3-TTS / CosyVoice providers: availability and voices, without loading a model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.tts.providers.base import TTSModelNotAvailableError, TTSStreamingNotSupportedError
from app.tts.providers.cosyvoice_provider import CosyVoice3Provider
from app.tts.providers.qwen3_provider import Qwen3TTSProvider, download_command
from app.tts.runtime import create_tts_provider

pytestmark = pytest.mark.anyio

SPEAKERS = ["serena", "vivian", "uncle_fu", "ryan", "aiden", "ono_anna", "sohee", "eric", "dylan"]


def _model_dir(tmp_path: Path, *, kind: str = "custom_voice", speakers: list[str] = SPEAKERS, weights: bool = True) -> Path:
    d = tmp_path / "Qwen3-TTS-test"
    (d / "speech_tokenizer").mkdir(parents=True)
    cfg = {"tts_model_type": kind, "talker_config": {"spk_id": {s: i for i, s in enumerate(speakers)}}}
    (d / "config.json").write_text(json.dumps(cfg))
    if weights:
        (d / "model.safetensors").write_bytes(b"\x00")
        (d / "speech_tokenizer" / "model.safetensors").write_bytes(b"\x00")
    return d


@pytest.fixture
def qwen_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    """These checks come after the package check; CI does not install qwen-tts (local backend only)."""
    import importlib.machinery
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a: importlib.machinery.ModuleSpec("qwen_tts", None) if name == "qwen_tts" else real(name, *a),
    )


def _provider(path: Path) -> Qwen3TTSProvider:
    return Qwen3TTSProvider(model="Qwen3-TTS-test", model_path=path, device="cpu", dtype="auto")


async def test_missing_package_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "qwen_tts" else real(name, *a))
    status = await _provider(_model_dir(tmp_path)).status()
    assert status.model_available is False and "qwen-tts package is not installed" in (status.message or "")


async def test_missing_model_reports_download_command(tmp_path: Path, qwen_installed: None) -> None:
    p = _provider(tmp_path / "nothing")
    status = await p.status()
    assert status.model_available is False and status.ready is False
    assert download_command("Qwen3-TTS-test") in (status.message or "")
    with pytest.raises(TTSModelNotAvailableError):
        await p.ensure_ready()


async def test_incomplete_download_is_not_available(tmp_path: Path, qwen_installed: None) -> None:
    p = _provider(_model_dir(tmp_path, weights=False))
    assert (await p.status()).model_available is False
    assert set(p.missing_files()) == {"model.safetensors", "speech_tokenizer/model.safetensors"}


async def test_non_customvoice_model_is_rejected(tmp_path: Path, qwen_installed: None) -> None:
    status = await _provider(_model_dir(tmp_path, kind="base")).status()
    assert status.model_available is False and "CustomVoice" in (status.message or "")


async def test_available_model_exposes_only_native_english_voices(tmp_path: Path, qwen_installed: None) -> None:
    p = _provider(_model_dir(tmp_path))
    assert (await p.status()).model_available is True
    voices = {v.id: v for v in p.voices()}
    assert set(voices) == {"aiden", "ryan"}  # Chinese/Japanese/Korean speakers are not offered as English
    assert voices["aiden"].accent == "american" and voices["aiden"].accent_source
    assert voices["ryan"].accent == "unspecified"  # not labelled without a source
    assert all(v.gender == "male" for v in voices.values())
    assert not any(v.accent == "british" or v.gender == "female" for v in voices.values())


async def test_voices_follow_the_model_config(tmp_path: Path) -> None:
    p = _provider(_model_dir(tmp_path, speakers=["vivian", "aiden"]))
    assert [v.id for v in p.voices()] == ["aiden"]


async def test_capabilities_are_honest(tmp_path: Path) -> None:
    p = _provider(_model_dir(tmp_path))
    assert p.controls.streaming is False and p.controls.pitch is False and p.controls.expressiveness is False
    with pytest.raises(TTSStreamingNotSupportedError):
        await p.open_stream(None)  # type: ignore[arg-type]


async def test_cosyvoice_is_prepared_but_not_available(tmp_path: Path) -> None:
    p = CosyVoice3Provider(model="Fun-CosyVoice3-0.5B-2512", model_path=tmp_path, device="auto")
    status = await p.status()
    assert status.model_available is False and "not installed" in (status.message or "")
    assert p.voices() == []
    with pytest.raises(TTSModelNotAvailableError):
        await p.ensure_ready()


def test_provider_selection() -> None:
    s = get_settings()
    assert create_tts_provider(s.model_copy(update={"tts_provider": "qwen3"})).name == "qwen3"
    assert create_tts_provider(s.model_copy(update={"tts_provider": "cosyvoice3"})).name == "cosyvoice3"
