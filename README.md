<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0B1220,55:0D9488,100:0F172A&height=190&section=header&text=AI%20SALES%20CALLING%20AGENT&fontSize=34&fontColor=ffffff&fontAlignY=38&animation=fadeIn" width="100%" alt="AI SALES CALLING AGENT project banner" />

**Self-hosted voice AI and product knowledge platform**

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=500&size=16&duration=2800&pause=900&color=0D9488&center=true&vCenter=true&width=720&lines=Self-hosted%20voice%20AI%20and%20product%20knowledge%20platform;Open-source+project+%7C+Engineering+in+progress" alt="Animated project tagline" />

[Repository](https://github.com/shahbaz-khan10/colling-agent) · [Issues](https://github.com/shahbaz-khan10/colling-agent/issues)

</div>

> An open-source, self-hosted voice-agent platform combining a FastAPI backend, local language and speech models, product knowledge, and CRM workflows. Real phone deployment requires separate telephony setup.

---

# AI Sales Calling Agent

An open-source, self-hosted platform for an AI outbound sales calling agent.

**Current state: Phase 12 (production deployment) is built and tested on the development PC, but not yet deployed to a real server, domain or phone network.** The platform has a
FastAPI backend, PostgreSQL with migrations, a Next.js dashboard, a local LLM
"brain" served by Ollama, local speech-to-text (faster-whisper), local
text-to-speech (Qwen3-TTS) and a real-time conversation engine. You can talk
to the agent with a microphone. It waits until you finish, answers by voice,
remembers the conversation, and stops talking when you interrupt.

The agent answers product questions from your own catalogue: price, offers,
stock, features, FAQs and imported documents. It refuses to state a price,
discount or stock level that is not in the catalogue.

- **Products:** manage the catalogue.
- **Live Conversation:** talk to the agent.
- **AI Playground:** type to the agent.

On a CPU the spoken answer takes about 9-17 s to start (measured below).
The agent can also make and receive phone calls through Asterisk (SIP). That is off
by default and needs a SIP trunk for real numbers: see [docs/TELEPHONY.md](docs/TELEPHONY.md).

The CRM keeps customers, leads, call history and follow-ups, and is updated after every call.
It needs a sign-in: see [docs/CRM.md](docs/CRM.md). Phase details: [docs/PHASE_STATUS.md](docs/PHASE_STATUS.md).

For a server with your own domain, HTTPS, monitoring, backups and CI/CD, see
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) (`docker-compose.prod.yml`, `scripts/prod/`).

## Contents

- [Architecture](#architecture)
- [AI brain (Ollama)](#ai-brain-ollama)
- [Speech-to-text (faster-whisper)](#speech-to-text-faster-whisper)
- [Text-to-speech (Qwen3-TTS)](#text-to-speech-qwen3-tts)
- [Real-time voice conversation](#real-time-voice-conversation)
- [Product knowledge (RAG)](#product-knowledge-rag)
- [Customers, leads and follow-ups (CRM)](#customers-leads-and-follow-ups-crm)
- [Dashboard and analytics](#dashboard-and-analytics)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Environment configuration](#environment-configuration)
- [Run with Docker](#run-with-docker)
- [Local development](#local-development)
- [Database migrations](#database-migrations)
- [Testing](#testing)
- [API endpoints](#api-endpoints)
- [Troubleshooting](#troubleshooting)

## Architecture

```
 Browser ──► Next.js (frontend :3000) ──► FastAPI (backend :8000) ──► PostgreSQL (:5432)
              │ dashboard, AI Playground   │ /health, /api/v1/*         │ orgs, users, conversations
              └ /api/status, /api/ai/*     │ SQLAlchemy 2 + Alembic     └ persistent volume
                (server-side proxies)      └ app/ai ──► Ollama (:11434, on the host or in Docker)
```

| Layer    | Technology                                                   |
| -------- | ------------------------------------------------------------ |
| Backend  | Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.1, Alembic, psycopg 3 |
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4 |
| AI       | Ollama (local inference), default model `qwen3.5:4b-q4_K_M`; httpx async client |
| Database | PostgreSQL 17                                                |
| Infra    | Docker, Docker Compose                                       |
| Tests    | Pytest, HTTPX (FastAPI TestClient), TypeScript + Next.js build |

The dashboard never calls the backend directly from the browser. Its own
server route `/api/status` calls the backend over the internal Docker network
(`BACKEND_INTERNAL_URL`), so the backend URL is not baked into the frontend
build.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

```
.
├── backend/
│   ├── app/
│   │   ├── ai/             # AI brain: providers/, services/, prompts/, safety/, schemas/
│   │   ├── api/            # deps.py, v1/router.py, v1/endpoints/{health,system,ai}.py
│   │   ├── core/           # config, logging, middleware, exceptions
│   │   ├── database/       # declarative Base, mixins, engine/session
│   │   ├── models/         # Organization, User, Conversation, ConversationMessage
│   │   ├── schemas/        # Pydantic response models
│   │   ├── services/       # health and system-info logic
│   │   ├── utils/
│   │   └── main.py         # app factory, ASGI entry point app.main:app
│   ├── alembic/            # migration environment + versions/
│   ├── tests/
│   ├── requirements.txt / requirements-dev.txt
│   └── Dockerfile          # targets: development, production
├── frontend/
│   ├── src/app/            # layout, dashboard, playground, [module] placeholders, api/{status,ai}
│   ├── src/components/     # AppShell, Sidebar, Topbar, StatusPanel, playground/*
│   ├── src/lib/            # navigation, config
│   ├── src/types/
│   └── Dockerfile          # targets: dev, runner
├── docs/                   # ARCHITECTURE, DEVELOPMENT, PHASE_STATUS
├── scripts/generate_env.py # creates .env with random secrets
├── docker-compose.yml      # production-like stack
├── docker-compose.dev.yml  # hot-reload overrides
├── docker-compose.ollama.yml # optional: run Ollama in a container
└── .env.example
```

## AI brain (Ollama)

The AI runs locally through [Ollama](https://ollama.com). The app **never
downloads models**. If the configured model is missing, the API answers
with a clear error that says how to install it.

```bash
ollama list                         # what is installed
ollama pull qwen3.5:4b-q4_K_M       # install the default model (~3.3 GB)
```

Choose the model with `OLLAMA_MODEL` (exact name from `ollama list`). The
backend checks each model's reported capabilities. Embedding-only models
are refused. The `think` (reasoning) flag is sent only to models that
support it, and it is off by default because it adds seconds to every reply.

**Where Ollama runs decides the URL:**

| Backend runs… | Ollama runs… | Setting |
| ------------- | ------------ | ------- |
| on your machine | on your machine | `OLLAMA_BASE_URL=http://127.0.0.1:11434` |
| in Docker | on your machine | nothing to do: Compose uses `OLLAMA_DOCKER_URL` (default `http://host.docker.internal:11434`) |
| in Docker | in Docker | `docker compose -f docker-compose.yml -f docker-compose.ollama.yml up -d`, then `docker compose exec ollama ollama pull <model>` |

Inside a container, `localhost` is the container itself, not your machine.
On Linux hosts, start Ollama with `OLLAMA_HOST=0.0.0.0:11434` so containers
can reach it. Compose already maps `host.docker.internal` for Linux.

**Response modes.** Each conversation is either `phone` (the default: 1 to 3
short spoken sentences, no markdown) or `chat` (text, a little longer).
Replies are cleaned and cut at a sentence boundary to
`AI_PHONE_MAX_SENTENCES` / `AI_PHONE_MAX_CHARS`.

**Safety.** The system prompt forbids inventing prices, discounts,
warranties, stock or features, and forbids claiming actions such as placing
an order. A guardrail also checks every sentence the model produces. A
sentence that states a price, warranty or stock claim without verified data,
or that offers a discount or claims an action, is replaced with a standard
"that needs to be verified" reply. Replies say which rule fired
(`guardrails.rules`). This is a pattern check, not a guarantee.

**Try it:** open the dashboard → **AI Playground**.

## Speech-to-text (faster-whisper)

Audio is transcribed locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
(Whisper models running on CTranslate2). No cloud API is used.

```
upload ─► size/format check ─► temp file ─► decode check + duration limit ─► Whisper (CPU or GPU)
                                                                        │
                                       optional: transcript ─► Phase 2 AI brain (same memory, prompts, guardrails)
```

The code lives in `backend/app/stt/`. Routes only parse the request; the
work is in `STTService`, behind an `STTProvider` interface. A future
provider (another engine, or a streaming one for live calls) plugs in there.
The interface already defines `AudioChunk`, `PartialTranscript`,
`FinalTranscript` and `StreamingSession` for real-time transcription. No
provider implements streaming yet.

### 1. Download a model (once)

The app **never downloads models by itself**. Until a model is on disk,
`GET /api/v1/stt/health` answers `503` with the command to run.

```bash
cd backend
python -m app.stt.download            # the model in STT_MODEL (default: small)
python -m app.stt.download small.en   # or any name from: python -m app.stt.download --list
```

Models are stored in `models/stt/` at the repository root (git-ignored).
The Docker backend reads the same folder.

| Model | Download | Notes |
| ----- | -------- | ----- |
| `tiny` / `tiny.en` | ~75 MB | Fastest, least accurate |
| `base` / `base.en` | ~145 MB | |
| `small` / `small.en` | ~465 MB | **Default.** Good accuracy on clear speech, fine on CPU |
| `medium` / `medium.en` | ~1.5 GB | Better with accents and noise; slow on CPU |
| `large-v3`, `large-v3-turbo`, `distil-large-v3` | 1.5–3 GB | Most accurate; use a GPU |

`.en` models are English-only and somewhat more accurate for English.
Multilingual models are needed for `STT_LANGUAGE=auto`.

### 2. Configure

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `STT_PROVIDER` | `faster_whisper` | Engine |
| `STT_MODEL` | `small` | Model name (table above), a Hugging Face CTranslate2 repo id, or a local folder |
| `STT_DEVICE` | `auto` | `auto` (GPU if its CUDA libraries load, otherwise CPU), `cpu`, `cuda` |
| `STT_COMPUTE_TYPE` | `int8` | `int8` (smallest, CPU+GPU), `int8_float16` / `float16` (GPU), `float32` |
| `STT_LANGUAGE` | `en` | Language code, or `auto` to detect |
| `STT_BEAM_SIZE` | `5` | Higher = slightly more accurate, slower |
| `STT_VAD_FILTER` | `true` | Skip silence/non-speech (Silero VAD); reduces made-up text in silent parts |
| `STT_MODEL_DIR` | `models/stt` | Where models are stored (relative to the repo root) |
| `STT_CPU_THREADS` | `0` | CPU threads (0 = automatic) |
| `STT_MAX_FILE_MB` | `25` | Upload limit |
| `STT_MAX_DURATION_SECONDS` | `600` | Audio length limit |
| `STT_MAX_CONCURRENCY` | `1` | Transcriptions at the same time; more requests wait |
| `STT_PRELOAD_MODEL` | `true` | Load the model at startup if it is already downloaded |

### CPU setup

Nothing extra: `pip install -r requirements.txt` includes faster-whisper,
CTranslate2 and PyAV (which bundles FFmpeg, so no system FFmpeg is needed).
Use `STT_COMPUTE_TYPE=int8`. Measured on this project's dev machine, the
`small` model transcribed 12 s of clear speech in about 1.7 s on CPU.

### NVIDIA GPU setup

CTranslate2 needs the CUDA 12 **cuBLAS** and **cuDNN 9** libraries. Either
install the CUDA 12 toolkit and cuDNN 9 system-wide, or install them into
the virtualenv with pip (Windows and Linux, ~1.5 GB):

```bash
cd backend
pip install -r requirements-gpu.txt
```

The backend finds the pip-installed libraries by itself. With
`STT_DEVICE=auto`, it runs a short warm-up on the GPU at load time and falls
back to CPU (with a log warning) if the libraries are missing. With
`STT_DEVICE=cuda`, it refuses to fall back and reports the error. `GET
/api/v1/stt/health` shows the device actually in use. Measured on an RTX 3050
(8 GB), the same 12 s clip took about 0.6 s.

The Whisper model and the Ollama model share GPU memory. With `small` (int8)
and a 4B Ollama model, an 8 GB card was nearly full (7.2 GB). If you run out
of memory, use `STT_DEVICE=cpu` or a smaller model.

The Docker image has no CUDA libraries, so **STT runs on CPU inside Docker**.

### Supported audio

WAV, MP3, M4A/AAC (MP4 audio), FLAC, OGG (Vorbis/Opus) and WebM (Opus), up
to `STT_MAX_FILE_MB` and `STT_MAX_DURATION_SECONDS`. The format is detected
from the file's content, not its name. Uploads are streamed to a private
temporary file, decoded only by FFmpeg (never executed) and deleted when the
request ends. Empty, damaged, too long and unsupported files get a clear
`4xx` error.

### Use it

```bash
# transcription only
curl -F "file=@call.mp3" http://localhost:8000/api/v1/stt/transcribe \
     -H "Authorization: Bearer $TOKEN"

# transcription + AI reply, continuing a conversation
curl -F "file=@call.wav" -F "ai_reply=true" \
     -F "conversation_id=3f0c...-uuid" http://localhost:8000/api/v1/stt/transcribe \
     -H "Authorization: Bearer $TOKEN"
```

```json
{
  "transcription": {
    "text": "Hello, I am calling about the wireless headphones you ordered last week.",
    "no_speech": false, "has_low_confidence": false,
    "language": "en", "language_probability": 1.0,
    "audio_duration_s": 11.81, "speech_duration_s": 11.2,
    "processing_ms": 1650.2, "total_ms": 1702.9,
    "model": "small", "device": "cpu", "compute_type": "int8", "detected_format": "wav",
    "segments": [{ "start": 0.0, "end": 4.6, "text": "Hello, I am calling about...", "avg_logprob": -0.12,
                   "no_speech_prob": 0.01, "low_confidence": false }]
  },
  "ai_requested": true,
  "ai_response": { "conversation_id": "…", "reply": { "content": "…" }, "…": "same shape as POST /api/v1/ai/chat" },
  "ai_skipped_reason": null,
  "ai_error": null
}
```

Form fields: `file` (required), `language` (`en`, `auto`, …), `ai_reply`
(`true`/`false`, default `false`), `conversation_id`, `mode`
(`phone`/`chat`, new conversations only), `channel`. When `ai_reply=true`,
the transcript is sent through the normal Phase 2 chat service, so it is
stored in the same conversation with the same memory and guardrails. If the
AI step fails, the transcript is still returned with `ai_error` set.
Without speech, the AI is not called (`ai_skipped_reason: "no_speech"`).

**Try it:** dashboard → **Speech to Text**.

### Quality and limits

- Accuracy depends on the model, the audio and the speaker. Whisper handles
  American, British and many other English accents, natural pauses and
  moderate background noise reasonably well. It is not perfect, and phone
  audio (8 kHz) is harder than studio audio. Larger models do better.
- Segments the model was unsure of are returned with `low_confidence: true`
  (low average log-probability or high no-speech probability). The text is
  kept as heard, not "corrected". `condition_on_previous_text` is off, so
  one mistake does not repeat through long audio.
- Whisper can still produce text for unclear audio or noise. Treat
  low-confidence segments with care.
- Files are transcribed as a whole. There is no live/streaming
  transcription yet, and no telephone audio input.
- One model is loaded per backend process. Concurrent requests queue behind
  `STT_MAX_CONCURRENCY`.

## Text-to-speech (Qwen3-TTS)

Speech is generated locally with [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)
through the official `qwen-tts` package. Nothing is sent to a cloud service.

```
text ─► cleanup (markdown/URLs removed) ─► sentence chunks ─► Qwen3-TTS ─► trim + fades
     ─► join with short pauses ─► optional tempo change / resample ─► WAV | MP3 | PCM
```

Code: `backend/app/tts/`. Routes call `TTSService`, which talks to a
`TTSProvider`. `qwen3` is implemented. `cosyvoice3` is prepared as an
alternative: it reports "not installed" until its official package and
model are set up (see `app/tts/providers/cosyvoice_provider.py`).

### Voices: what the model really offers

The `Qwen3-TTS-12Hz-*-CustomVoice` models have 9 preset speakers. Only two
are native English speakers, and **both are male**:

| Voice id | Accent | Gender | Source |
| -------- | ------ | ------ | ------ |
| `aiden` | American | male | Qwen3-TTS model card ("Sunny American male voice") |
| `ryan` | not stated (listed as `unspecified`) | male | model card gives no accent |

**There is no English female voice and no British voice** in these models,
so none is offered. `GET /api/v1/tts/voices` lists
`unavailable_profiles: ["american female", "british male", "british female"]`.
The other speakers (Chinese, Japanese and Korean natives) are not offered as
English voices. The accent labels come from the publisher. They have not
been rated by listeners in this project.

Controls:
- **Speed:** 0.8–1.25×. It is applied after generation with FFmpeg `atempo`,
  which keeps the pitch. At 1.0 the audio is untouched; other values add
  slight processing artefacts.
- **Pitch:** not supported.
- **Style/expressiveness:** not supported. The 0.6B model ignores
  instructions; the 1.7B CustomVoice model accepts them, but they are not
  wired in yet.
- **Rhythm and question intonation:** come from the model itself, which
  follows punctuation. The service only adds a configurable pause between
  sentence chunks (`TTS_SENTENCE_PAUSE_MS`).
- **No breathing sounds** are added.

### Install (local backend only)

TTS runs in the local backend (virtualenv). It is **not** included in the
Docker image. There, `GET /api/v1/tts/health` reports that the package is
not installed.

```bash
cd backend
# 1. PyTorch: CPU build (~1 GB)…
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
#    …or, for an NVIDIA GPU, a CUDA build (~4 GB more on disk):
# pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
# 2. qwen-tts and the libraries it imports
pip install -r requirements-tts.txt
pip install qwen-tts==0.1.1 --no-deps
# 3. the model (never downloaded automatically)
python -m app.tts.download            # TTS_MODEL, default Qwen3-TTS-12Hz-0.6B-CustomVoice (~2.5 GB)
```

`qwen-tts` is installed with `--no-deps` because its package metadata also
requires `gradio`, which only its demo UI uses and which would pull in other
web-framework versions. Installing `transformers==4.57.3` downgrades
`huggingface_hub` to 0.36. faster-whisper works with that version, and all
STT tests pass with it.

Run the backend locally to use it:

```bash
cd backend && uvicorn app.main:app --port 8000      # or any free port
cd frontend && BACKEND_INTERNAL_URL=http://127.0.0.1:8000 npm run dev
```

### Configure

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `TTS_PROVIDER` | `qwen3` | `qwen3` or `cosyvoice3` (prepared, not installed) |
| `TTS_MODEL` | `Qwen3-TTS-12Hz-0.6B-CustomVoice` | Folder under `TTS_MODEL_DIR`, or an absolute path. `…-1.7B-CustomVoice` is also supported |
| `TTS_MODEL_DIR` | `models/tts` | Relative to the repo root (git-ignored) |
| `TTS_DEVICE` | `auto` | GPU if PyTorch has CUDA, else CPU; or `cpu` / `cuda` |
| `TTS_DTYPE` | `auto` | bfloat16 on GPU and on CPUs with native BF16 (AVX512-BF16/AMX), else float32 |
| `TTS_DEFAULT_VOICE` | `aiden` | A voice id from `/voices` |
| `TTS_DEFAULT_SPEED` | `1.0` | 0.8–1.25 |
| `TTS_DEFAULT_FORMAT` | `wav` | `wav`, `mp3`, `pcm` (raw 16-bit mono) |
| `TTS_SAMPLE_RATE` | `0` | 0 = model rate (24 kHz); 8000/16000 for telephony |
| `TTS_MAX_TEXT_CHARS` | `1000` | Request limit |
| `TTS_CHUNK_MAX_CHARS` | `300` | Long text is generated in whole-sentence chunks of this size |
| `TTS_SENTENCE_PAUSE_MS` | `180` | Silence between chunks |
| `TTS_STREAMING` | `true` | Phone calls: play a sentence while it is being generated (NVIDIA GPU only) |
| `TTS_TIMEOUT_SECONDS` | `180` | Per request |
| `TTS_MAX_CONCURRENCY` | `1` | Generations at once (others wait) |
| `TTS_PRELOAD_MODEL` | `false` | Load at startup if downloaded (~3.5 GB RAM on CPU) |

### Use it

```bash
# JSON with base64 audio + metadata
curl -X POST localhost:8000/api/v1/tts/synthesize -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
     -d '{"text":"Hi, do you have a minute?","voice":"aiden","speed":1.0,"format":"wav"}'

# raw audio file
curl -X POST localhost:8000/api/v1/tts/synthesize -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
     -d '{"text":"Hi!","format":"mp3","response":"audio"}' -o hi.mp3

# customer text -> AI brain (same memory) -> spoken reply
curl -X POST localhost:8000/api/v1/tts/chat -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
     -d '{"message":"Do you sell wireless headphones?","voice":"aiden"}'
```

`/synthesize` returns `audio` (format, mime type, sample rate, duration, size,
base64), `text` (what was spoken), `voice`, `speed`, `chunks`, `timing`
(`processing_ms`, `model_ms`, `first_chunk_ms`, `real_time_factor`),
`provider`, `model` and `device`. `/chat` returns the normal Phase 2 chat
result in `chat` and the audio in `speech`. If speech fails, the text reply
is still returned with `tts_error`.

`POST /api/v1/tts/stream` answers **501**: speech is not streamed over HTTP. On
phone calls it is, with an NVIDIA GPU (`TTS_STREAMING=true`): the customer hears the
start of a sentence while the rest is being generated. On a CPU sentences stay whole.

### Measured performance (this project's dev machine)

Ryzen 5 7500F (6 cores), 32 GB RAM, CPU-only PyTorch 2.15, 0.6B model:

| Setting | Real-time factor (generation time ÷ audio length) | RAM |
| ------- | -------------------------------------------------- | --- |
| bfloat16 (auto on this CPU) | **2.7–3.0** (5 s of speech ≈ 14 s) | ~3.4 GB |
| float32 | ~5.2 | ~5.3 GB |

The model loads in about 11 s. **CPU generation is not fast enough for live
calls.** The audience waits several times the length of each reply. A GPU
was not tested: the 8 GB card was already in use by Ollama and another LLM
server, and only CPU PyTorch was installed to save disk space.

Intelligibility was checked by transcribing generated speech with the Phase 3
Whisper model. Every test sentence, including numbers and dates, came back
word for word. This shows the speech is clear. It does **not** measure how
natural or human-like it sounds; that needs human listening tests.

**Try it:** run the local backend + frontend, then dashboard → **Text to Speech**.

## Real-time voice conversation

The browser streams microphone audio over a WebSocket. The backend decides
when the customer has finished, then reuses the Phase 2-4 parts: Whisper
turns the words into text, Ollama answers using the conversation's memory,
and Qwen3-TTS speaks the answer, one sentence at a time.

```
mic ─► AudioWorklet (16 kHz PCM, 64 ms) ─► WebSocket ─► Silero VAD (32 ms frames) ─► endpointer
                                                                                       │ end of turn
browser plays WAV sentences ◄── WebSocket ◄── Qwen3-TTS ◄── Ollama + memory ◄── Whisper ◄┘
```

Code: `backend/app/realtime/`, `api/v1/endpoints/realtime.py`, and the
frontend's `src/lib/voiceClient.ts`, `public/worklets/pcm-capture.js` and
`src/components/conversation/`.

### How it decides you have finished

- **Speech detection:** Silero VAD v6 (the ONNX model that ships inside
  faster-whisper, so nothing extra is downloaded), ~0.1 ms per 32 ms frame.
- **Start:** at least `CONV_MIN_SPEECH_MS` (250) of speech, so clicks and
  coughs are ignored. The 300 ms before that are kept, so the first syllable
  is not lost.
- **End:** `CONV_END_SILENCE_MS` (800) of continuous silence. Shorter pauses
  (breathing, thinking) stay inside the same sentence.
- **Unfinished sentences:** if the words so far end like "...with the" or
  "because", the agent waits `CONV_INCOMPLETE_WAIT_MS` (1200) longer.
- **The customer goes on talking** after the agent started preparing an
  answer, but before any of it was played: that answer is withdrawn (removed
  from memory) and both parts are answered as one message. The agent never
  speaks over the customer.

### Turn-taking and interruption

States:

| State | Meaning |
| --- | --- |
| `idle` | Not connected |
| `listening` | Waiting for the customer to speak |
| `customer_speaking` | Hearing the customer |
| `processing` | Speech to text, AI, first sentence of speech |
| `ai_speaking` | Playing the answer |
| `interrupted` | The customer cut in |

Every state change is sent to the browser.

**Barge-in:** while the agent talks, `CONV_BARGE_IN_MIN_MS` (300) of clear
speech stops it. Then:

- the browser stops playback at once and drops queued sentences;
- the backend cancels speech generation inside the model (measured: stopped
  97 ms after the cancel);
- memory keeps only the sentences the customer actually heard;
- the customer's new words become the next turn.

Use headphones: with speakers, the microphone may hear the agent.

**Silence:** after `CONV_SILENCE_TIMEOUT_S` (10) the agent asks "Sorry, are you
still there?". After `CONV_MAX_REPROMPTS` (1) such check-ins it ends the session.

**Errors never end the session:**

| Failure | What happens |
| --- | --- |
| STT fails | The agent says "Sorry, I didn't catch that…" |
| Ollama fails or exceeds `CONV_RESPONSE_TIMEOUT_S` | The agent apologises. A late reply is not saved. |
| TTS fails or is missing | The reply is shown as text |
| No words in the audio | Ignored |
| Bad client message | The client gets an `error` event |
| Network drop | The session closes cleanly. Reconnect with the same `conversation_id` to keep the memory. |

### Use it

Run the **local** backend (it has TTS) and the frontend:

```bash
cd backend && uvicorn app.main:app --port 8000
cd frontend && BACKEND_INTERNAL_URL=http://127.0.0.1:8000 BACKEND_PUBLIC_URL=http://localhost:8000 npm run dev
```

Open **Live Conversation**, allow the microphone, put on headphones and talk.

- The page shows the engine state, a live transcript, response times per
  turn and an event log.
- `CORS_ORIGINS` must include the page's address, because the WebSocket
  only accepts those origins.
- In Docker the engine works, but answers as **text only**: TTS is local only
  (see Phase 4).

WebSocket `ws://<backend>/api/v1/realtime/ws`, from the client:

- first message: `{"type":"start","ticket","conversation_id"?,"voice"?,"speed"?}`. The ticket comes from
  `POST /api/v1/realtime/ticket`, works once and for one minute;
- then binary 16-bit little-endian mono PCM at 16 kHz;
- JSON `{"type":"playback","event":"started"|"ended"|"error","seq":n}` and `{"type":"stop"}`.

The server sends JSON events, listed in `app/api/v1/endpoints/realtime.py`.

Events of each session (timings, states, error codes, never the spoken
words) are stored in the `conversation_events` table:
`GET /api/v1/realtime/events?session_id=…` or `?conversation_id=…`.

### Measured response time (this machine: CPU TTS, GPU Whisper and Ollama)

| | Measured |
| --- | --- |
| Speech to text (one turn) | 0.26-0.75 s |
| AI reply (Ollama, qwen3.5 4B) | 0.4-4.2 s |
| First spoken sentence (Qwen3-TTS 0.6B, CPU) | 7.8-16 s |
| End of turn detected → first audio | 8.7-17.3 s (5 turns) |
| From the customer's last word | the above + 0.8 s (end-of-speech silence) |
| Customer starts talking → agent stops (barge-in) | 0.58 s (engine test with real models) |

**This is not natural conversational speed.** Speech generation on the CPU
is the bottleneck. A GPU with free memory for TTS (or a faster TTS engine) is
needed before calling real customers.

## Product knowledge (RAG)

The agent answers product questions from the catalogue in PostgreSQL. Code is in:

- `backend/app/knowledge/`;
- `api/v1/endpoints/products.py` and `knowledge.py`;
- the frontend's `src/components/products/`.

### Product data

Each product has these fields:

| Field | Notes |
| --- | --- |
| `name` * | Unique, case-insensitive. |
| `sku` | Unique. |
| `category`, `description` | |
| `features` | A list. |
| `specifications` | `[{name, value}]`, or `{"Battery": "8 hours"}` in JSON. |
| `price`, `currency` | `currency` defaults to `KNOWLEDGE_DEFAULT_CURRENCY`. |
| `price_updated_at` | When the price was confirmed. Set to now whenever the price changes, unless you give it. |
| `offers` | `[{title, description, discount_percent \| discount_amount, valid_from, valid_until}]` |
| `stock_status` | `in_stock`, `low_stock`, `out_of_stock`, `preorder`, `discontinued` or `not_tracked` (the default). |
| `stock_quantity`, `stock_updated_at` | `stock_updated_at` is set to now whenever stock changes. |
| `faqs` | `[{question, answer}]` |
| `limitations` | A list. |
| `related` | Names or SKUs of other products. |
| `is_active` | Inactive products are never used in answers. |

### Import formats

Import with `POST /api/v1/products/import` or on the **Products** page. Every
file is validated first. If any row is invalid, nothing is saved, and the
error lists every problem with its row and field. `dry_run=true` checks a
file without saving it.

| File | Becomes | Format |
| --- | --- | --- |
| `.json` | products | A product object, a list of them, or `{"products": [...]}`, with the fields above. |
| `.csv` | products | One product per row, with a `name` column; see the format below. |
| `.pdf`, `.docx`, `.txt`, `.md` | a document | Text is extracted, cleaned and split into chunks. It can be attached to a product (`product_id`). |

The CSV format:

- comma, semicolon and tab separators all work;
- list fields use `|` between items, for example `features`: `IPX5 | 8 hours battery`;
- `specifications`: `Weight: 6 g | Charging: USB-C`;
- `faqs`: `Can I swim? => No | Is there a case? => Yes`;
- one offer per row, in the `offer_title`, `offer_discount_percent` or
  `offer_discount_amount`, `offer_valid_from` and `offer_valid_until` columns.

Existing products are matched by SKU, then by name, and updated. Unknown
columns are ignored with a warning. A scanned PDF with no text layer is
rejected, because OCR is not included.

### How an answer is built

1. **Indexing.** Description, features, specifications, each FAQ, limitations
   and document paragraphs are split into chunks of about 700 characters,
   prefixed with the product name. Each chunk is embedded with **`bge-m3`**
   (1024 dimensions, multilingual) through the Ollama server that already runs
   the chat model. Embeddings are stored in PostgreSQL
   (`knowledge_chunks.embedding real[]`); no separate vector database is added.
   **Price, stock and offers are never put in chunks.** Chunks are rebuilt only
   when the descriptive text changes.
2. **Search.**
   - The customer's message is embedded (~35 ms).
   - It is compared by cosine similarity with every chunk in an in-memory
     index (<1 ms for thousands of chunks), plus a small keyword bonus.
   - The index reloads itself when the tables change.
   - If embeddings are unavailable, keyword search is used instead.
3. **Which product.**
   - Products named in the message (name, SKU, or a distinctive model word).
   - Otherwise the product the previous answer was about, so "How much is
     it?" works.
   - Otherwise the products of the best matching chunks.
   - If two products match equally and the question needs one ("how much"),
     the agent is told to ask which one.
4. **Facts.** For up to 3 products, the **current row** is read and turned
   into a fact sheet:
   - The price appears only if it was confirmed within
     `KNOWLEDGE_PRICE_MAX_AGE_DAYS` (90). An older price is described as
     out of date, without the amount.
   - Only offers valid today are listed.
   - Stock appears only if updated within `KNOWLEDGE_STOCK_MAX_AGE_DAYS` (7).
   - A missing detail is written as "not in the catalogue, needs to be
     confirmed".

   Matching FAQ and document excerpts are added, with any amounts in them
   replaced by "[price: see catalogue]".
5. **Answer.** Ollama gets the fact sheets, excerpts and notes in the system
   prompt. The guardrails then check every sentence:
   - a price, in digits or in words, must equal a catalogue price or an offer
     price;
   - a percent-off must equal a current offer;
   - "in stock" needs current in-stock data;
   - a warranty claim must appear in the facts.

   A sentence that fails is replaced by "I'd need to verify that". Each
   reply stores its sources in the message meta (`knowledge_sources`), and
   `/ai/chat` returns them in `knowledge`.

This path is used by everything that talks to the agent: the AI Playground,
Speech to Text with an AI reply, and Live Conversation (voice).

### Use it

```bash
ollama pull bge-m3                # once; ~1.2 GB, runs on the CPU
```

Then use the **Products** page to add or import products, and the "Test a
customer question" box there to see what the agent is given. To change
knowledge:

- edit a product (prices and stock take effect on the next question);
- re-import the file;
- delete a document.

If the embedding model was down, run **Reindex** or `POST /api/v1/knowledge/reindex`.

### Measured (this machine; bge-m3 on CPU, qwen3.5 4B on GPU)

| | Measured |
| --- | --- |
| Embedding a product (5 chunks) | 120-390 ms |
| Retrieval per question (embed + search + read facts) | 41-63 ms |
| Whole text turn with knowledge (retrieval + Ollama) | 0.6-1.5 s |

## Sales intelligence

Needs, budget, recommendations, objections, lead score, follow-up and analytics:
[docs/SALES.md](docs/SALES.md).

## Customers, leads and follow-ups (CRM)

Create the first account, then open `/customers`:

```bash
cd backend
alembic upgrade head
python -m app.auth.cli --email you@example.com --name "Your Name" --company "Your Company"
```

Roles, rules after a call, API, privacy and limits: [docs/CRM.md](docs/CRM.md).

## Dashboard and analytics

`/` shows the key figures, `/sales` leads and confirmed sales, `/analytics` calls, AI performance
and reports (CSV, Excel). They use the CRM sign-in. After updating, run
`pip install -r requirements.txt` and `alembic upgrade head`.
Definitions, API and limits: [docs/ANALYTICS.md](docs/ANALYTICS.md).

## Prerequisites

- **Docker** with Docker Compose v2 (`docker compose version`)
- **Ollama** with at least one chat model installed (for the AI features)
- A downloaded speech model for speech-to-text (`python -m app.stt.download`, see above)
- Optional, for text-to-speech: PyTorch, qwen-tts and a Qwen3-TTS model (~4 GB disk, ~3.5 GB RAM, see above)
- For local development without Docker:
  - **Python 3.12+**
  - **Node.js 20.9+** and npm
  - A PostgreSQL server (the Compose `postgres` service works for this)

## Installation

```bash
git clone <repo-url> ai-sales-calling-agent
cd ai-sales-calling-agent
python scripts/generate_env.py     # writes .env with random SECRET_KEY and DB password
```

Or copy the template and edit it by hand: `cp .env.example .env`.

## Environment configuration

All configuration comes from `.env` at the repository root. `.env` is
git-ignored; only `.env.example` is committed.

| Variable            | Required | Purpose |
| ------------------- | -------- | ------- |
| `APP_ENV`           | no  | `development`, `test`, `staging` or `production`. API docs are off in `production`. |
| `APP_NAME`          | no  | Display name used by the API and dashboard. |
| `SECRET_KEY`        | yes | At least 32 random characters. The `.env.example` placeholder is refused in production. |
| `POSTGRES_USER`     | yes | Database user created by the postgres container. |
| `POSTGRES_PASSWORD` | yes | Its password. Use letters and digits only (it is placed in a URL). |
| `POSTGRES_DB`       | yes | Database name. |
| `DATABASE_URL`      | yes (outside Docker) | `postgresql+psycopg://user:pass@host:5432/db`. Compose overrides it to point at the `postgres` service. |
| `FRONTEND_URL`      | no  | Public URL of the dashboard. |
| `BACKEND_URL`       | no  | Public URL of the API. |
| `CORS_ORIGINS`      | no  | Comma-separated browser origins allowed to call the API. |
| `LOG_LEVEL`         | no  | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `LOG_JSON`          | no  | `true` for JSON logs, `false` for plain text. |
| `OLLAMA_BASE_URL`   | no  | Ollama URL when the backend runs on your machine (default `http://127.0.0.1:11434`). |
| `OLLAMA_DOCKER_URL` | no  | Ollama URL used by the backend container (default `http://host.docker.internal:11434`). |
| `OLLAMA_MODEL`      | no  | Model name as `ollama list` shows it. Must be installed. |
| `OLLAMA_TIMEOUT` / `OLLAMA_CONNECT_TIMEOUT` | no | Seconds to wait for output / for a connection (60 / 10). |
| `OLLAMA_KEEP_ALIVE` | no  | How long Ollama keeps the model loaded (`10m`). |
| `OLLAMA_MAX_RETRIES`| no  | Retries for transient errors (2). Timeouts are never retried. |
| `AI_TEMPERATURE` / `AI_MAX_TOKENS` / `AI_NUM_CTX` | no | Generation settings (0.4 / 256 / 8192). |
| `AI_CONTEXT_MESSAGES` | no | Earlier messages sent with each turn (12). |
| `AI_STREAMING_ENABLED` | no | Allow streamed replies (`true`). |
| `AI_ENABLE_THINKING` | no | Model reasoning, for models that support it (`false`). |
| `AI_PRELOAD_MODEL`  | no  | Load the model at startup (`true`). Never downloads. |
| `AI_MAX_INPUT_CHARS` | no | Longest accepted message (2000). |
| `AI_PHONE_MAX_SENTENCES` / `AI_PHONE_MAX_CHARS` | no | Spoken reply limits (3 / 350). Chat mode allows 3x. |
| `AI_ASSISTANT_NAME` / `AI_COMPANY_NAME` | no | Optional persona names. |
| `AI_ENGLISH_VARIANT` | no | `american` or `british`. |
| `FRONTEND_PORT` / `BACKEND_PORT` / `POSTGRES_PORT` | no | Host ports used by Compose (defaults 3000 / 8000 / 5432). |

Missing or invalid values stop the backend at startup with a list of what is
wrong, for example:

```
Invalid or missing configuration:
  - SECRET_KEY: required environment variable is not set
  - DATABASE_URL: required environment variable is not set
Copy .env.example to .env and fill in the values (see README.md).
```

Docker Compose also refuses to start if `POSTGRES_*` or `SECRET_KEY` is missing.

## Run with Docker

```bash
docker compose up -d --build
docker compose ps            # all three services should be "healthy"
```

| Service   | URL |
| --------- | --- |
| Dashboard | http://localhost:3000 (or `FRONTEND_PORT`) |
| API       | http://localhost:8000 (or `BACKEND_PORT`) |
| API docs  | http://localhost:8000/docs (not in production) |
| Postgres  | `localhost:5432`, bound to 127.0.0.1 only |

The backend applies migrations (`alembic upgrade head`) every time it starts.
Startup order is postgres (healthy) → backend (healthy) → frontend.

```bash
docker compose logs -f backend      # follow logs
docker compose down                 # stop (data is kept in the postgres_data volume)
docker compose down -v              # stop and DELETE the database volume
```

**Hot-reload development stack** (source mounted into the containers):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

## Local development

Start only the database in Docker, then run the apps on your machine:

```bash
docker compose up -d postgres
```

Backend:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload          # http://localhost:8000
```

Frontend:

```bash
cd frontend
npm install
npm run dev                            # http://localhost:3000
```

The frontend's status route calls `http://localhost:8000` by default. Set
`BACKEND_INTERNAL_URL` to change that.

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for conventions and how to add
modules.

## Database migrations

Run from `backend/`, with `DATABASE_URL` reachable:

```bash
alembic upgrade head                                  # apply all migrations
alembic revision --autogenerate -m "add products"     # create a migration from model changes
alembic downgrade -1                                  # roll back one migration
alembic current                                       # show the applied revision
alembic check                                         # fail if models and migrations differ
```

Always read an autogenerated migration before committing it. New models must
be imported in `app/models/__init__.py` or autogenerate will not see them.

Inside Docker: `docker compose exec backend alembic current`.

## Testing

Backend (needs the database for tests marked `db`):

```bash
cd backend
pytest                          # all tests (real-model tests skip if Ollama/model is missing)
pytest -m "not db"              # skip tests that need PostgreSQL
pytest -m "not db and not ollama"  # pure unit tests only
```

Most AI tests use a fake model provider. They are fast and give the same
result every run. `tests/test_ollama_integration.py` calls the real model.
STT tests likewise use a fake speech model (`tests/stt_fakes.py`). They test
validation and wiring, not accuracy. `tests/test_stt_integration.py` (marker
`stt`) runs the real Whisper model and is skipped if it is not downloaded:

TTS tests use a fake voice model (`tests/tts_fakes.py`). `tests/test_tts_integration.py`
(marker `tts`) runs the real Qwen3-TTS model (~30 s on CPU) and is skipped
without qwen-tts or the model.

```bash
pytest -m stt                   # real speech model only
pytest -m tts                   # real voice model only
pytest -m "not db and not ollama and not stt and not tts"  # pure unit tests only
```

The voice engine tests (`tests/test_realtime_engine.py`, `test_realtime_api.py`)
use synthetic audio, an energy-based stand-in for VAD and scripted STT/AI/TTS.
They cover these cases:

- a complete sentence;
- a pause in the middle of a sentence;
- a question;
- a slow speaker;
- an unfinished sentence;
- an interruption, and the agent stopping;
- memory across turns;
- an STT error;
- a slow AI;
- silence.

Product knowledge tests:

- `test_knowledge_units.py`: parsing, chunking, fact sheets, guardrails and the index;
- `test_knowledge_api.py`: CRUD, imports, embeddings, search and reindex;
- `test_knowledge_rag.py`: answers, follow-ups, invented and outdated prices,
  unknown questions;
- a voice test in `test_realtime_api.py`.

They use a deterministic fake embedder and a scripted chat model.
`tests/test_knowledge_integration.py` asks the real models a scripted
customer conversation and prints the answers:

```bash
pytest -m "ollama and db" tests/test_knowledge_integration.py -s
```

`tests/test_realtime_integration.py` runs the whole chain with real models
(Silero, Whisper, Ollama, Qwen3-TTS, PostgreSQL) and a synthesized customer
voice (~90 s on CPU):

```bash
pytest -m "stt and tts and ollama" tests/test_realtime_integration.py -s   # prints the timings
```

Frontend (type check + production build, then browser tests):

```bash
cd frontend
npm run check
npm run test:e2e                # needs the frontend running; E2E_BASE_URL defaults to http://localhost:3000
```

The browser tests (`frontend/e2e/`) use Playwright with your installed
Google Chrome and mock the backend, so they check UI states, not the models.

Latest recorded results are in [docs/PHASE_STATUS.md](docs/PHASE_STATUS.md).

## API endpoints

The AI, speech, voice, product and knowledge endpoints need a sign-in (`Authorization: Bearer <token>`)
or the `X-API-Key` header (= `TELEPHONY_API_KEY`). Only an owner or admin, or a program with the key, may
change the catalogue. Health checks are open. Create the first user as described in [docs/CRM.md](docs/CRM.md#start).
In the `curl` examples of this file, `$TOKEN` is the `token` from the login:

```bash
curl -s localhost:8000/api/v1/auth/login -H 'content-type: application/json' \
  -d '{"email": "you@example.com", "password": "..."}'
```

| Method | Path                   | Description |
| ------ | ---------------------- | ----------- |
| GET    | `/health`              | App and database health. `200` when healthy, `503` when the database is unreachable. |
| GET    | `/api/v1/health`       | Same as `/health`, versioned. |
| GET    | `/api/v1/system/info`  | Public service info: name, version, environment, API version, phase, uptime. No secrets or host details. |
| POST   | `/api/v1/ai/chat`      | Send a message, get the reply. Omit `conversation_id` to start a new conversation. `"stream": true` returns server-sent events. |
| POST   | `/api/v1/ai/conversations` | Create an empty conversation (`mode`: `phone`/`chat`). |
| GET    | `/api/v1/ai/conversations` | List recent conversations. |
| GET    | `/api/v1/ai/conversations/{id}` | One conversation. |
| GET    | `/api/v1/ai/conversations/{id}/messages` | Its messages, oldest first. |
| POST   | `/api/v1/ai/conversations/{id}/reset` | Delete its messages, keep the conversation. |
| DELETE | `/api/v1/ai/conversations/{id}` | Delete it with all messages (204). |
| GET    | `/api/v1/ai/models`    | Installed models with capabilities; marks the configured one. |
| GET    | `/api/v1/ai/health`    | Ollama reachable? Configured model installed and loaded? `200` ok, `503` otherwise. |

Chat example:

```bash
curl -s localhost:8000/api/v1/ai/chat -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message": "Hi, what does your premium plan cost?"}'
```

```json
{
  "conversation_id": "0dd4a3e7-…",
  "reply": { "role": "assistant", "content": "I don't have verified pricing information for our packages. What matters most to you about the premium plan?", "…": "…" },
  "model": "qwen3.5:4b-q4_K_M",
  "usage": { "prompt_tokens": 365, "completion_tokens": 19, "total_tokens": 384 },
  "latency": { "total_ms": 788.3, "model_ms": 781.1, "first_token_ms": null },
  "guardrails": { "triggered": false, "rules": [], "truncated": false }
}
```

`usage` is `null` when the model server reports no token counts; numbers are
never estimated. Streaming (`"stream": true`) sends `start`, then one `delta`
per finished sentence (each already checked by the guardrails), then `done`
with the same body as above, or `error`.

AI errors: `503 llm_unavailable` (Ollama unreachable), `503 model_not_available`
(model not installed; `details.installed_models` lists what is), `503
model_not_supported`, `504 llm_timeout`, `502 llm_bad_response`, `422
message_too_long`, `404 conversation_not_found`.

Example:

```json
GET /api/v1/health
{
  "status": "ok",
  "app": { "status": "ok", "latency_ms": null, "message": null },
  "database": { "status": "ok", "latency_ms": 0.9, "message": null },
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-15T07:56:46.441911Z"
}
```

Every error uses one shape and every response carries an `X-Request-ID` header:

```json
{ "error": { "code": "not_found", "message": "Not Found", "request_id": "6a74e5db..." } }
```

Speech-to-text:

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/api/v1/stt/transcribe` | Transcribe an uploaded audio file (multipart); optional AI reply. `413` too large, `415` unsupported format, `422` empty/damaged/too long, `503` model not downloaded. |
| GET | `/api/v1/stt/health` | Provider, model, whether it is downloaded and loaded, device, limits. `503` when not ready. |
| GET | `/api/v1/stt/models` | Model names, the configured model and whether it is downloaded, supported formats, download command. |

Text-to-speech:

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/api/v1/tts/synthesize` | Text → speech (`wav`/`mp3`/`pcm`, JSON or raw audio). `422` empty/too long text, unknown voice, bad settings; `503` model missing; `504` timeout. |
| POST | `/api/v1/tts/chat` | Customer text → Phase 2 AI reply → speech of the reply. |
| POST | `/api/v1/tts/stream` | `501`: speech is streamed on phone calls only. |
| GET | `/api/v1/tts/health` | Provider, model, downloaded/loaded, device, dtype. `503` when not ready. |
| GET | `/api/v1/tts/voices` | Voices the model really has, supported controls, formats, unavailable profiles. |

Products and knowledge:

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/api/v1/products` | Add a product. `409` name/SKU taken, `422` invalid. |
| GET | `/api/v1/products` | List (`q`, `category`, `active`, `limit`, `offset`). |
| GET / PUT / DELETE | `/api/v1/products/{id}` | Read, update (fields left out are kept) or delete. |
| POST | `/api/v1/products/import` | Multipart `file` (+ `product_id`, `title`, `dry_run`). `413`, `415`, `422` with row errors. |
| POST | `/api/v1/knowledge/search` | `{query, limit, product_id?}` → matching chunks and current catalogue facts. |
| POST | `/api/v1/knowledge/reindex` | `{product_id?, force?}`: rebuild changed chunks, embed pending ones. |
| GET | `/api/v1/knowledge/health` | Embedding model, counts, pending chunks. `503` when embeddings are unavailable. |
| GET / DELETE | `/api/v1/knowledge/documents[/{id}]` | Imported documents. |

Real-time conversation:

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/api/v1/realtime/ticket` | Permission for a signed-in user to open one voice WebSocket. |
| WS | `/api/v1/realtime/ws` | Voice conversation (see "Real-time voice conversation"). Only origins in `CORS_ORIGINS`. |
| GET | `/api/v1/realtime/health` | VAD, STT, AI and TTS readiness, open sessions, timing settings. `degraded` without TTS, `503` when unusable. |
| GET | `/api/v1/realtime/events` | Logged session events, by `session_id` or `conversation_id`. |

## Troubleshooting

**`Bind for 0.0.0.0:3000 failed: port is already allocated`.** Another
program uses that port. Set `FRONTEND_PORT` (or `BACKEND_PORT`,
`POSTGRES_PORT`) in `.env`. If you change `FRONTEND_PORT`, update
`FRONTEND_URL` and `CORS_ORIGINS` to the same port.

**`required variable POSTGRES_PASSWORD is missing`.** There is no `.env`.
Run `python scripts/generate_env.py`.

**Backend is `unhealthy` or keeps restarting.** Run `docker compose logs backend`.
A configuration error is printed as a list of variables. A migration error
appears before Uvicorn starts.

**Password authentication failed after changing `POSTGRES_PASSWORD`.**
Postgres sets the password only when the volume is first created. Either
change it back, or reset the data with `docker compose down -v` (this
deletes all data).

**Dashboard shows "Backend API: Unavailable".** The frontend container
cannot reach `http://backend:8000`. Check that `docker compose ps` shows
the backend as healthy.

**Dashboard shows "Database: Unavailable" while the backend is connected.**
PostgreSQL is down or unreachable from the backend. Check `docker compose ps postgres`.

**Local `pytest` fails with connection errors.** Start the database
(`docker compose up -d postgres`) and check that `DATABASE_URL` in `.env`
uses `localhost` and the right `POSTGRES_PORT`.

**AI Playground says "Cannot connect to the Ollama server".** Check that
Ollama is running (`ollama list`). For a backend in Docker, check
`OLLAMA_DOCKER_URL`; it must not be `localhost`. On Linux, Ollama must
listen on `0.0.0.0`.

**"Model '…' is not installed in Ollama".** Run the `ollama pull` command
from the message, or set `OLLAMA_MODEL` to a model from `ollama list`, then
restart the backend.

**The first reply is slow (several seconds).** The model is being loaded
into memory, or the prompt cache is cold. `AI_PRELOAD_MODEL=true` loads it at
startup and `OLLAMA_KEEP_ALIVE` keeps it loaded. Later replies take well
under a second on a mid-range GPU.

**Connections are ~2 s slow on Windows.** `localhost` resolves to IPv6
first. Use `127.0.0.1` in `DATABASE_URL` and `OLLAMA_BASE_URL`, as the
defaults now do.

**"Speech model '…' is not downloaded".** Run `python -m app.stt.download`
in `backend/` (it uses `STT_MODEL`), then restart the backend or press
refresh on the Speech to Text page. For Docker, the model must be in
`./models/stt` on the host.

**Speech runs on CPU although there is an NVIDIA GPU.** The backend log says
`GPU unavailable for speech model, falling back to CPU` with the reason,
usually `cublas64_12.dll` / `libcublas.so.12` not found. Install
`requirements-gpu.txt` or the CUDA 12 + cuDNN 9 libraries. Inside Docker,
STT always uses the CPU.

**`CUDA out of memory` during transcription.** Ollama and Whisper share the
GPU. Use `STT_DEVICE=cpu`, a smaller `STT_MODEL`, or a smaller Ollama model.

**Text to Speech says "The qwen-tts package is not installed in this backend".**
You are using the Docker backend; TTS runs only in the local backend (see
"Text-to-speech").

**Speech generation is very slow.** On CPU it takes about 3× the length of
the audio (bfloat16) or 5× (float32). Keep text short, or use a CUDA build of
PyTorch with a GPU that has free memory.

**Products page: "embeddings unavailable" / chunks pending.** Run `ollama pull bge-m3`
(or set `KNOWLEDGE_EMBEDDING_MODEL` to an installed embedding model), then
**Reindex**. Search still works by keyword meanwhile.

**The agent says it needs to confirm a price that is in the catalogue.** The
price is older than `KNOWLEDGE_PRICE_MAX_AGE_DAYS`. Save the product again (or set
`price_updated_at`) to confirm it.

**Live Conversation: "The connection to the voice engine failed".** The browser
connects to `BACKEND_PUBLIC_URL` directly. Check that this address is right
for the browser, and that the page's address is in `CORS_ORIGINS`.

**The agent interrupts itself or stops for no reason.** The microphone hears
the speakers. Use headphones, or raise `CONV_BARGE_IN_MIN_MS` /
`CONV_BARGE_IN_THRESHOLD`.

**The agent cuts me off while I think.** Raise `CONV_END_SILENCE_MS` (e.g. 1200).

**Scripts fail in the container with `/bin/sh^M`.** A shell script was
checked out with Windows line endings. `.gitattributes` forces LF; run
`git add --renormalize .` if needed.
