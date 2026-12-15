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

## Frontend conventions

- TypeScript strict mode. Shared types live in `src/types/`.
- Reusable UI goes in `src/components/`. Page-specific pieces can stay next to the page.
- Navigation is defined only in `src/lib/navigation.ts`.
- Call the backend from server code (route handlers or server components)
  using `backendInternalUrl()`. If the browser must call the API directly
  later, add a `NEXT_PUBLIC_` variable and add the origin to `CORS_ORIGINS`.
- Do not show invented numbers. Empty states should say plainly that no
  data exists yet.

## Tests

| Suite | Command | Needs |
| ----- | ------- | ----- |
| Backend, all | `pytest` | PostgreSQL at `DATABASE_URL`, migrations applied |
| Backend, no DB | `pytest -m "not db"` | nothing (real-model tests skip without Ollama) |
| Backend, real model | `pytest -m ollama` | Ollama running with `OLLAMA_MODEL` installed |
| Backend, real speech model | `pytest -m stt` | `STT_MODEL` downloaded (`python -m app.stt.download`) |
| Frontend | `npm run check` (tsc + `next build`) | Node 20.9+ |
| Frontend, browser | `npm run test:e2e` | frontend running at `E2E_BASE_URL`, Google Chrome installed |

`tests/conftest.py` sets `APP_ENV=test` and a test `SECRET_KEY` when they
are not already set, and turns off model preloading (LLM and STT). `test_database.py`
runs inside a transaction that is rolled back. The AI API tests write through
the real store and delete the conversations they created when they finish.
They use the development database, so run them against a disposable database
if that matters to you.
