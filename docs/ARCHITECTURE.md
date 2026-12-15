# Architecture

## Goals of the foundation

1. Every later phase (telephony, speech, LLM, RAG, campaigns) plugs into a
   fixed structure without reshaping what already exists.
2. Everything is self-hostable and open source.
3. Configuration is explicit and fails fast; secrets never leak into
   responses or logs.
4. Health is reported honestly. A component is shown as "ok" only after a
   real check succeeds.

## Runtime topology

```
                ┌──────────────────────────── Docker network "internal" ───────────────────────────┐
 Browser ──────►│ frontend (Next.js, :3000)                                                         │
                │   pages: dashboard + module placeholders                                          │
                │   GET /api/status ── server-side fetch ──► backend (FastAPI, :8000)               │
                │                                              /health, /api/v1/*                   │
                │                                              SQLAlchemy pool ──► postgres (:5432) │
                └───────────────────────────────────────────────────────────────────────────────────┘
```

- **postgres** is published on `127.0.0.1` only, for local tools.
- **backend** runs `alembic upgrade head` on start (`docker-entrypoint.sh`,
  disable with `RUN_MIGRATIONS=false`), then Uvicorn. Its Docker health check
  calls `/health`, which includes the database. So "backend healthy" means
  the API and the database both answer.
- **frontend** depends on a healthy backend. Its health check calls its own
  `/api/status` route, which always answers 200 when the Next.js server is
  up. The route reports backend and database state in its body, so an
  outage elsewhere does not mark the frontend unhealthy.

## Backend layers

```
app/
  main.py            create_app(): logging, CORS, middleware, error handlers, routers
  core/
    config.py        Settings (pydantic-settings); load_settings() turns validation
                     errors into a readable ConfigurationError
    logging.py       JSON or text logs; request id taken from a ContextVar
    middleware.py    X-Request-ID (accepts a safe incoming id or generates one),
                     one log line per request
    exceptions.py    AppError hierarchy + handlers → {"error": {code, message, request_id}}
  api/
    deps.py          SettingsDep, DbSession (typed Depends aliases)
    v1/router.py     aggregates endpoint routers under /api/v1
    v1/endpoints/    thin handlers; logic lives in services/
  services/          health_service, system_service
  schemas/           Pydantic response models (the API contract)
  database/
    base.py          Base with a constraint naming convention, UUIDPrimaryKeyMixin,
                     TimestampMixin
    session.py       lazy engine (pool_pre_ping, connect timeout), get_db(),
                     check_database_connection()
  models/            ORM models; all imported in models/__init__.py for Alembic
```

Request flow: `RequestContextMiddleware` → `CORSMiddleware` → router →
endpoint → service → database. Exceptions go to the central handlers.

### Design decisions

| Decision | Reason |
| -------- | ------ |
| Sync SQLAlchemy with psycopg 3 | Simple and well supported. FastAPI runs sync endpoints in a thread pool. Moving to `AsyncSession` later stays local to `database/session.py` and the endpoints. |
| Lazy engine | Importing the app (tests, Alembic, tooling) never opens a connection. |
| `SecretStr` for `SECRET_KEY` and `DATABASE_URL` | They are masked in `repr()` and in logs. |
| Health returns 503 when the DB is down | Load balancers and Docker see the real state. The body still says which component failed. |
| Generic DB error text in responses | Driver errors can contain host or user names. Only the exception type is logged. |
| `/api/v1/system/info` has a fixed allow-list of fields | It is unauthenticated: no versions of dependencies, paths, hosts or config. |
| Constraint naming convention | Alembic migrations get stable, predictable constraint names. |
| UUID primary keys | IDs can be generated anywhere and do not reveal record counts. |
| Dashboard reads status through a Next.js route | The backend URL is a runtime server variable, not a build-time browser variable, and CORS is not needed for the dashboard itself. |

## AI brain (Phase 2)

```
app/ai/
  providers/base.py          LLMProvider interface; ChatMessage, GenerationOptions, ChatResult,
                             StreamChunk, ModelInfo, TokenUsage; error types
  providers/ollama_provider.py  httpx.AsyncClient against Ollama's /api/{tags,show,chat,ps,version}
  services/llm_service.py    applies configured generation settings; measures + logs every call
  services/conversation_store.py  PostgreSQL persistence (sync, run in worker threads)
  services/conversation_service.py the turn loop (below)
  prompts/system_prompts.py  persona + rules + verified-facts block + response-mode block
  safety/guardrails.py       plain-speech cleanup, length limits, unverified-claim checks
  knowledge.py               KnowledgeRetriever interface (NoKnowledgeRetriever until Phase 6)
  runtime.py                 builds the services at startup; FastAPI deps; LLMError → HTTP
api/v1/endpoints/ai.py       thin HTTP layer
```

Nothing outside `providers/` knows about Ollama. Adding another backend
(vLLM, llama.cpp server, a hosted API) means one new `LLMProvider` and one
line in `create_provider()`.

### One turn

```
POST /api/v1/ai/chat
  1. validate input (length limit) ── preflight: is the model installed & chat-capable?
  2. load or create the conversation; take its per-conversation lock
  3. last AI_CONTEXT_MESSAGES messages of THIS conversation (starts on a user turn)
  4. KnowledgeRetriever.retrieve(text)  → [] in Phase 2
  5. system prompt = persona + style + strict fact rules + verified facts + mode rules
  6. generate: complete, or streamed token by token
  7. ResponseShaper, per sentence: strip markdown/links/emoji → check rules → enforce limits
  8. store user + assistant message in one transaction (row lock keeps sequence numbers gap-free)
```

Nothing is written when generation fails, so retrying does not duplicate the
user's message. Model availability is checked before the conversation is
created, so a missing model does not leave empty conversations behind.

### Streaming

The SSE stream sends one `delta` per **finished sentence**, not per token.
Every sentence is checked by the guardrails before it leaves the server.
The same unit will feed text-to-speech later. When a length limit is reached
or a rule is broken, the server stops reading from the model and closes the
connection, which stops generation. The model does not keep running in the
background.

### Guardrails

| Rule | Applies | Examples caught |
| ---- | ------- | --------------- |
| `price` | no verified data | "$49", "120 dollars", "priced at 99" |
| `warranty` | no verified data | "2-year warranty" |
| `stock` | no verified data | "in stock", "ships today" (negated forms allowed) |
| `discount` | always | "20% off", "I can give you a discount" |
| `action_claim` | always | "I've placed your order", "I'll send you an email" (negated forms allowed) |

The breaking sentence and everything after it are dropped. Sentences before
it are kept, and the standard verification reply is appended. The rule
names are stored in the message's `meta` and returned in the API response.

### Latency

- The async httpx client reuses connections. Connect and read timeouts are separate.
- The model is preloaded at startup and kept in memory (`OLLAMA_KEEP_ALIVE`).
- `think` is off for models that support reasoning.
- The system prompt is short (~350 tokens) and history is capped (`AI_CONTEXT_MESSAGES`).
- `AI_NUM_CTX` bounds memory use and `AI_MAX_TOKENS` bounds reply length.
- Logged per call: model, status, wall time, time to first token, Ollama's own load,
  prompt and generation durations, and token counts (only when Ollama returns them).

Measured on the development machine (RTX 3050 8 GB, `qwen3.5:4b-q4_K_M`,
model already loaded): about 0.35 to 0.8 s per reply, and about 0.1 s to the
first sentence when streaming. The first turn after a restart took about
3 to 4 s.

### Concurrency and isolation

Messages are only ever queried by `conversation_id`. A per-conversation
`asyncio.Lock` serialises turns inside one backend process. The database row
lock protects message ordering across processes, but two processes could
still each answer the same conversation concurrently. Run a single backend
worker until that is addressed (see PHASE_STATUS).

## Data model

```
organizations                         users
─────────────                         ─────
id          uuid PK                   id               uuid PK
name        varchar(200)              organization_id  uuid FK → organizations.id (ON DELETE CASCADE), indexed
slug        varchar(100) UNIQUE       email            varchar(320) UNIQUE
is_active   bool  default true        full_name        varchar(200)
created_at  timestamptz default now() role             enum user_role(owner, admin, member) default member
updated_at  timestamptz default now() is_active        bool default true
                                      created_at / updated_at
```

`Organization` is the tenant boundary. Each future entity will carry an
`organization_id`:

```
Organization ─┬─ User
              ├─ AIAgent          (persona, voice, language, allowed products)
              ├─ Product          (catalogue, prices, approved claims)
              ├─ Customer ── Order
              ├─ Campaign ── Call ── Conversation (turns, transcript)
```

These are not implemented. They are listed so the shape is agreed early.

Phase 2 added:

```
conversations                               conversation_messages
─────────────                               ─────────────────────
id               uuid PK                    id                uuid PK
organization_id  uuid FK (nullable until    conversation_id   uuid FK → conversations (CASCADE)
                 auth exists), indexed      sequence          int, UNIQUE(conversation_id, sequence)
title            varchar(200)               role              enum message_role(system, user, assistant)
channel          enum(playground, api, phone) content         text
response_mode    enum(phone, chat)          model             varchar(200)
external_ref     varchar(200), indexed      prompt_tokens / completion_tokens  int, NULL if not reported
model            varchar(200)               latency_ms        float
message_count    int                        finish_reason     stop | length | guardrail | length_limit
last_message_at  timestamptz                meta              jsonb (mode, guardrail rules, timings)
created_at / updated_at                     created_at
```

`external_ref` will link a conversation to a phone call or CRM session in later phases.

## Frontend

- App Router. `layout.tsx` wraps every page in `AppShell` (sidebar, top bar,
  mobile drawer, `StatusProvider`).
- `StatusProvider` polls `/api/status` every 15 s and shares the result with
  the top bar badge and the dashboard `StatusPanel`, so there is one request
  loop.
- Navigation is defined once in `src/lib/navigation.ts`. The `[module]`
  route renders an honest "Not available yet" placeholder for each item and
  returns 404 for unknown slugs (`dynamicParams = false`).
- No sample data, fake metrics or simulated calls are shown anywhere.

## Extension points for later phases

| Need | Where it goes |
| ---- | ------------- |
| Product knowledge / RAG (Phase 6) | implement `KnowledgeRetriever` in `app/ai/knowledge.py` and pass it in `app/ai/runtime.py`. Snippets reach the prompt, and the price, warranty and stock rules relax only for turns that have verified snippets. |
| Another LLM backend | a new `LLMProvider` in `app/ai/providers/`, selected by `AI_PROVIDER` |
| Voice (STT/TTS) | consume `ConversationService.chat_stream()`: each `delta` is a finished, checked sentence |
| New REST resource | `models/` + migration, `schemas/`, `services/`, `api/v1/endpoints/`, register in `api/v1/router.py` |
| New external service (LLM, STT, TTS, telephony) | a client under `services/` and its settings in `core/config.py`. Add a component to the health report only once it really exists. |
| Background or real-time work (calls, streaming audio) | a separate worker or media service in `docker-compose.yml` on the same network |
| New dashboard module | replace the placeholder by adding `src/app/<slug>/page.tsx`. It takes precedence over `[module]`. |
