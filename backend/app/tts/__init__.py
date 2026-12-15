"""Text-to-speech engine (Phase 4).

    providers/base.py               TTSProvider interface, VoiceProfile, errors, cancellation/stream contract
    providers/qwen3_provider.py     Qwen3-TTS CustomVoice via the official qwen-tts package
    providers/cosyvoice_provider.py CosyVoice 3 alternative (prepared, reports "not installed")
    audio.py                        trimming, fades, tempo, resampling, WAV/MP3/PCM encoding (in memory)
    service.py                      synthesis use-case, independent of HTTP
    runtime.py                      startup wiring, dependency, error mapping
    download.py                     explicit model download CLI (python -m app.tts.download)
"""
