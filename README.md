# AI Sales Calling Agent

An open-source, self-hosted platform for an AI outbound sales calling agent.

**Current state: Phase 2 (AI brain).** The platform has a FastAPI backend,
PostgreSQL with migrations, a Next.js dashboard, and a local LLM "brain"
served by Ollama. The brain keeps per-conversation memory, writes short
replies suited to phone calls, and refuses to invent prices or product
details. You can try it in the **AI Playground**. Speech, telephony, product
knowledge (RAG) and sales flows come in later phases. See
[docs/PHASE_STATUS.md](docs/PHASE_STATUS.md).

## Contents

- [Architecture](#architecture)
- [AI brain (Ollama)](#ai-brain-ollama)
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

## Prerequisites

- **Docker** with Docker Compose v2 (`docker compose version`)
- **Ollama** with at least one chat model installed (for the AI features)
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

Frontend (type check + production build):

```bash
cd frontend
npm run check
```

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

**Scripts fail in the container with `/bin/sh^M`.** A shell script was
checked out with Windows line endings. `.gitattributes` forces LF; run
`git add --renormalize .` if needed.
