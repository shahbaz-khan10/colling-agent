# AI Sales Calling Agent

An open-source, self-hosted platform for an AI outbound sales calling agent.

**Current state: Phase 3 (speech-to-text).** The platform has a FastAPI
backend, PostgreSQL with migrations, a Next.js dashboard, a local LLM
"brain" served by Ollama, and a local speech-to-text engine
(faster-whisper). The brain keeps per-conversation memory, writes short
replies suited to phone calls, and refuses to invent prices or product
details. Audio files can be transcribed and, optionally, answered by the
brain. Try them in the **AI Playground** and **Speech to Text** pages.
Voice output (TTS), telephony, real-time calls, product knowledge (RAG) and
sales flows come in later phases. See [docs/PHASE_STATUS.md](docs/PHASE_STATUS.md).

## Contents

- [Architecture](#architecture)
- [AI brain (Ollama)](#ai-brain-ollama)
- [Speech-to-text (faster-whisper)](#speech-to-text-faster-whisper)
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
curl -F "file=@call.mp3" http://localhost:8000/api/v1/stt/transcribe

# transcription + AI reply, continuing a conversation
curl -F "file=@call.wav" -F "ai_reply=true" \
     -F "conversation_id=3f0c...-uuid" http://localhost:8000/api/v1/stt/transcribe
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

## Prerequisites

- **Docker** with Docker Compose v2 (`docker compose version`)
- **Ollama** with at least one chat model installed (for the AI features)
- A downloaded speech model for speech-to-text (`python -m app.stt.download`, see above)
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

```bash
pytest -m stt                   # real speech model only
pytest -m "not db and not ollama and not stt"  # pure unit tests only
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
curl -s localhost:8000/api/v1/ai/chat -H 'content-type: application/json' \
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

**Scripts fail in the container with `/bin/sh^M`.** A shell script was
checked out with Windows line endings. `.gitattributes` forces LF; run
`git add --renormalize .` if needed.
