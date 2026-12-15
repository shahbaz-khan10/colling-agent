"""Speech-to-text engine (Phase 3).

    providers/base.py                  STTProvider interface, result types, streaming contract
    providers/faster_whisper_provider.py  local faster-whisper (CTranslate2), CPU or NVIDIA GPU
    audio.py                           upload storage + validation (format sniffing, limits, probing)
    service.py                         transcription use-case, independent of HTTP
    runtime.py                         startup wiring, dependencies, errors, upload size limit
    download.py                        explicit model download CLI (python -m app.stt.download)
"""
