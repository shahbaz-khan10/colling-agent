# Development guide

## Daily workflow

```bash
docker compose up -d postgres                 # database only
cd backend && source .venv/bin/activate        # Windows: .venv\Scripts\activate
uvicorn app.main:app --reload                  # API on :8000
cd frontend && npm run dev                     # dashboard on :3000
```

Or run everything with hot reload in containers:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

Note: the dev and production stacks build images with the same names. After
using the dev stack, run `docker compose up -d --build` to go back to the
production images.

## Before you push

```bash
cd backend  && pytest && alembic check
cd frontend && npm run check
```

## Backend conventions

- **Thin endpoints.** Handlers parse input, call a service, return a schema.
  Put logic in `app/services/`.
- **Schemas are the contract.** Every endpoint declares a `response_model`.
  Never return ORM objects directly.
- **Errors.** Raise `AppError` subclasses (`NotFoundError`, `ConflictError`,
  `ServiceUnavailableError`) for expected failures. Do not build error
  JSON by hand.
- **Settings.** Add new variables to `Settings` in `core/config.py` *and*
  to `.env.example` with a comment. Use `SecretStr` for anything secret.
  Required values get no default.
- **Database sessions.** Use the `DbSession` dependency. The caller commits;
  services should not commit on their own unless they own the unit of work.
- **Logging.** `logger = get_logger(__name__)`. Pass structured context with
  `extra={...}`. Never log secrets, full connection strings or customer
  personal data.
- **Models.** Inherit `UUIDPrimaryKeyMixin, TimestampMixin, Base`. Add a
  foreign key to `organizations.id` for tenant-owned data. Import the model
  in `app/models/__init__.py`.

## Adding a resource (checklist)

1. Model in `app/models/<name>.py`, imported in `app/models/__init__.py`.
2. `alembic revision --autogenerate -m "add <name>"`. Read the file, and fix
   enum drops or data migrations by hand.
3. `alembic upgrade head`, then test `alembic downgrade -1` and upgrade again.
4. Schemas in `app/schemas/<name>.py` (`<Name>Create`, `<Name>Read`, ...).
5. Service in `app/services/<name>_service.py`.
6. Router in `app/api/v1/endpoints/<name>.py`, registered in `app/api/v1/router.py`.
7. Tests in `backend/tests/`. Mark tests that need the database with `@pytest.mark.db`.

## AI brain conventions

- Business code calls `LLMService` / `ConversationService`, never a provider
  directly, and never imports from `providers/ollama_provider.py`.
- Provider errors are `LLMError` subclasses with a client-safe `message`.
  `app/ai/runtime.py` maps them to HTTP status codes.
- Never estimate token counts. Pass through only what the provider returns.
- Change prompts in `app/ai/prompts/system_prompts.py`, then update
  `tests/test_ai_prompts.py`. Keep the prompt short: it is sent on every turn.
- A new guardrail rule needs tests for what it should catch **and** for safe
  phrasings it must not flag (see `tests/test_ai_guardrails.py`).
- Use `tests/fakes.py::FakeProvider` for API tests. Put real-model checks in
  `tests/test_ollama_integration.py` (marked `ollama`, skipped when the model
  is not available).

## Speech-to-text conventions

- Routes call `STTService`, never a provider directly. New engines implement
  `STTProvider` (`app/stt/providers/base.py`).
- Provider errors are `STTError` subclasses with a client-safe `message`.
  Audio validation errors are `AppError` subclasses in `app/stt/audio.py`.
- Never download models from application code. Only `python -m app.stt.download` does.
- Never trust the file name: the format comes from `sniff_format()`. Anything
  written to disk must go through `store_upload()` so it is deleted.
- Use `tests/stt_fakes.py::FakeSTTProvider` and `make_wav()` for API tests.
  Real-model checks go in `tests/test_stt_integration.py` (marker `stt`).

## Text-to-speech conventions

- Routes call `TTSService`, never a provider directly. New engines implement
  `TTSProvider` (`app/tts/providers/base.py`).
- Only list a `VoiceProfile` the model really has. Set `accent` to
  `american`/`british` only with a source (`accent_source`); otherwise use
  `unspecified`.
- Declare capabilities in `VoiceControls`. The service rejects controls the
  provider lacks instead of ignoring them.
- Never download models from application code; only `python -m app.tts.download` does.
- Torch/qwen-tts are optional (`requirements-tts.txt`). Import them lazily,
  inside the provider, so the backend runs without them.
- Use `tests/tts_fakes.py::FakeTTSProvider` for API tests. Real-model checks
  go in `tests/test_tts_integration.py` (marker `tts`).

## Real-time conversation conventions

- The engine (`app/realtime/engine.py`) must not import FastAPI or WebSocket
  code. Transports use `feed_audio()`, `handle_client_event()` and `outbox`.
- Measure turn timing in audio time (frames), not with `asyncio.sleep`.
- The engine reaches STT, AI and TTS only through `ports.py`; adapters wrap
  the services.
- Never log or store what was said in `conversation_events`; store sizes,
  timings and codes.
- An error in one turn must leave the session in `LISTENING`, not raise.
- Engine tests use `tests/realtime_fakes.py`: `speech()`/`silence()` PCM,
  `EnergyDetector`, `FakeTranscriber`, `FakeBrain` (with memory),
  `FakeSpeaker`, and `Harness`, which plays the browser.

## Product knowledge conventions

- Price, stock and offers are read from `products` at answer time
  (`facts.build_fact_sheet`). Never add them to chunk text or prompts from
  any other source.
- A new claim type the agent may state from the catalogue must also get a
  value check in `app/ai/safety/guardrails.py` (`VerifiedFacts`).
- Retrieval must never break a conversation: `ConversationService` logs a
  failure and continues without knowledge.
- Tests use `tests/knowledge_fakes.py`:
  - `HashEmbedder` gives deterministic bag-of-words vectors;
  - `make_pdf` and `make_docx` build real files.

  Products created by tests start with `Kbtest`, and `cleanup()` removes them.

## Frontend conventions

- TypeScript strict mode. Shared types live in `src/types/`.
- Reusable UI goes in `src/components/`. Page-specific pieces can stay next to the page.
- Navigation is defined only in `src/lib/navigation.ts`.
- Call the backend from server code (route handlers or server components)
  using `backendInternalUrl()`. The only direct browser → backend connection
  is the voice WebSocket; its address comes from `BACKEND_PUBLIC_URL` via
  `/api/realtime/config`, and the page's origin must be in `CORS_ORIGINS`.
- Do not show invented numbers. Empty states should say plainly that no
  data exists yet.

## Tests

| Suite | Command | Needs |
| ----- | ------- | ----- |
| Backend, all | `pytest` | PostgreSQL at `DATABASE_URL`, migrations applied |
| Backend, no DB | `pytest -m "not db"` | nothing (real-model tests skip without Ollama) |
| Backend, real model | `pytest -m ollama` | Ollama running with `OLLAMA_MODEL` installed |
| Backend, real speech model | `pytest -m stt` | `STT_MODEL` downloaded (`python -m app.stt.download`) |
| Backend, real voice model | `pytest -m tts` | qwen-tts installed, `TTS_MODEL` downloaded (`python -m app.tts.download`) |
| Backend, product answers with real models | `pytest -m "ollama and db" tests/test_knowledge_integration.py -s` | Ollama with `OLLAMA_MODEL` and `KNOWLEDGE_EMBEDDING_MODEL` (`ollama pull bge-m3`) + PostgreSQL |
| Backend, voice engine end to end | `pytest -m "stt and tts and ollama" tests/test_realtime_integration.py -s` | all of the above + PostgreSQL + Windows speech synthesizer |
| Frontend | `npm run check` (tsc + `next build`) | Node 20.9+ |
| Frontend, browser | `npm run test:e2e` | frontend running at `E2E_BASE_URL`, Google Chrome installed (uses Chrome's fake microphone) |

`tests/conftest.py` sets `APP_ENV=test` and a test `SECRET_KEY` when they
are not already set, and turns off model preloading (LLM, STT and TTS). `test_database.py`
runs inside a transaction that is rolled back. The AI API tests write through
the real store and delete the conversations they created when they finish.
They use the development database, so run them against a disposable database
if that matters to you.
