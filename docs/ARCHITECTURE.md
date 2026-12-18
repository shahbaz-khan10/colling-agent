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

## Speech-to-text (Phase 3)

```
app/stt/
  providers/base.py                    STTProvider ABC, TranscriptionResult/Segment,
                                       STTModelStatus, errors, streaming contract
  providers/faster_whisper_provider.py faster-whisper (CTranslate2), CPU or NVIDIA GPU
  audio.py                             upload storage, format sniffing, probing, decoding
  service.py                           STTService: the transcription use-case (no HTTP)
  runtime.py                           startup, FastAPI dependency, error mapping, upload limit
  download.py                          explicit model download CLI
api/v1/endpoints/stt.py                POST /transcribe, GET /health, GET /models
```

### One transcription

1. `UploadSizeLimitMiddleware` refuses a body whose `Content-Length` is over
   `STT_MAX_FILE_MB` (+1 MB for form overhead) before reading it. It also
   counts streamed bytes for bodies without a length.
2. The route parses the multipart form itself (so upload errors keep their
   status codes). If `conversation_id` is given, it checks that it exists
   **before** transcribing.
3. `STTService.transcribe_upload` checks that the model is ready, then
   `store_upload` copies the upload in 1 MB chunks into a private temp file
   (`<tmp>/sales-agent-stt/`, created with mode 0700 where supported). The
   file extension must be in the supported list if present, and the first
   bytes must match a supported container (WAV/FLAC/OGG/WebM/MP4/MP3
   signatures). Executables, HTML, PDFs and the like are refused as `415`.
4. `probe_audio` opens the file with PyAV (FFmpeg) and checks that an
   audio track exists, that it decodes, and that the duration is within the
   limit. For files without a declared duration (browser WebM), it counts
   decoded samples and stops at the limit.
5. The provider decodes to 16 kHz mono float32 (bounded by the duration
   limit) and runs Whisper in a worker thread, behind a semaphore of size
   `STT_MAX_CONCURRENCY`. Segments with low average log-probability or a
   high no-speech probability are marked `low_confidence`; their text is not
   altered.
6. The temp file is deleted in a `finally` block, whatever happened.
7. With `ai_reply=true` and non-empty text, the transcript goes to the
   unchanged Phase 2 `ConversationService.chat()`. An AI failure is returned
   as `ai_error` next to the transcript, not as an HTTP error.

### Model loading

- Availability is checked with `download_model(..., local_files_only=True)`
  against `STT_MODEL_DIR`. A missing model is never fetched; health and
  transcribe return `503` with the download command.
- The model is loaded once (lazily, or at startup if `STT_PRELOAD_MODEL` and
  it is on disk) and shared by all requests.
- `STT_DEVICE=auto` loads on CUDA and runs a 1 s warm-up. The CUDA libraries
  are only loaded at that point, so a missing cuBLAS/cuDNN surfaces there
  and the model is reloaded on CPU. Pip-installed NVIDIA wheels are added to
  the DLL/library search path first.
- faster-whisper's own decoder is bypassed: version 1.2.1 passes an
  `av.open()` option that PyAV 16+ removed, so the app decodes with PyAV itself.

### Prepared for real-time

`STTProvider.open_stream()` returns a `StreamingSession` that takes
`AudioChunk`s (16 kHz s16le PCM by default) and yields `PartialTranscript` /
`FinalTranscript`. It raises `NotImplementedError` today. A later phase can
implement it (e.g. VAD-segmented Whisper, or a streaming engine) without
touching routes or the AI brain.

## Text-to-speech (Phase 4)

```
app/tts/
  providers/base.py                TTSProvider ABC, VoiceProfile, VoiceControls, errors,
                                   CancellationToken, AudioFrame/SpeechStream (future)
  providers/qwen3_provider.py      Qwen3-TTS CustomVoice via qwen-tts (local folder, HF offline)
  providers/cosyvoice_provider.py  CosyVoice 3 placeholder (reports "not installed")
  audio.py                         trim + fades, atempo, resample, WAV/MP3/PCM encode (in memory)
  service.py                       TTSService: validate → chunk → synthesize → post-process
  runtime.py / download.py         wiring, error mapping / explicit model download
api/v1/endpoints/tts.py            /synthesize, /chat, /stream (501), /health, /voices
```

### One synthesis

1. Validate before loading anything. The text is cleaned with the same
   `to_plain_speech` used for AI replies, and must be non-empty and within
   `TTS_MAX_TEXT_CHARS`. The voice must be in the provider's list, and speed,
   format and rate must be valid. Unsupported controls (e.g. `pitch`) are
   rejected, not ignored.
2. `ensure_ready()` loads the model once from `TTS_MODEL_DIR` with
   `HF_HUB_OFFLINE=1`, so a missing file is an error and never a download.
   Loading includes a short warm-up.
3. The text is split into whole-sentence chunks (`split_sentences` from the
   AI guardrails) of at most `TTS_CHUNK_MAX_CHARS`. Each chunk is generated
   in a worker thread under a `threading.Lock`; the model is not thread-safe.
   A service semaphore (`TTS_MAX_CONCURRENCY`) queues requests.
4. Each chunk is checked (non-empty, finite samples), trimmed of leading and
   trailing silence (50 ms margin kept) and given 10 ms fades. Chunks are
   joined with `TTS_SENTENCE_PAUSE_MS` of silence.
5. Tempo (if speed ≠ 1) and resampling (if a rate was requested) run through
   an FFmpeg filter graph in PyAV, then the audio is encoded in memory. No
   temporary files are written.
6. `CancellationToken` is checked before every chunk. The whole request is
   bounded by `TTS_TIMEOUT_SECONDS`. A chunk already running in a thread
   finishes in the background, and the lock keeps it from overlapping the
   next request.

`POST /tts/chat` calls the unchanged Phase 2 `ConversationService.chat()`,
then speaks `reply.content`. It validates the voice before calling the LLM,
and returns the text even when speech fails.

### Prepared for real-time calls

- `CancellationToken`: barge-in stops generation at the next chunk boundary
  (`TTSCancelledError`).
- `AudioFrame` (PCM s16le + the sentence it speaks + sequence number) and
  `SpeechStream` (async iterator with `cancel()`) define live playback.
  `open_stream()` raises `TTSStreamingNotSupportedError` today.
- `VoiceControls.streaming` is true when the provider can stream (Qwen3-TTS on a GPU, Phase 11).
  Only phone calls use it; `/tts/stream` answers 501.
- Phase 2 `chat_stream()` already yields one checked sentence at a time,
  which fits sentence-level synthesis.

## Real-time voice conversation (Phase 5)

```
app/realtime/
  vad.py          Silero VAD v6 (ONNX from faster-whisper): one shared model, per-stream LSTM state
  endpointing.py  frames + probabilities → SpeechStarted / SpeechEnded(utterance); "looks unfinished" check
  engine.py       VoiceSession: state machine, turn processing, barge-in, silence, errors
  ports.py        what the engine needs: Transcriber, Brain, Speaker
  adapters.py     ports implemented with STTService, ConversationService, TTSService
  events.py       EventRecord → conversation_events (batched, best effort)
  runtime.py      shared VAD model, event sink, open sessions
api/v1/endpoints/realtime.py   WebSocket /realtime/ws, /realtime/health, /realtime/events
```

The engine is independent of the transport. Audio goes in through
`feed_audio()` and client events through `handle_client_event()`. Everything
for the client comes out of an `outbox` queue, which the WebSocket handler
writes. Tests drive the same class directly.

### Timing is audio time

The endpointer counts frames, not wall-clock time. "800 ms of silence"
means 25 silent frames received, whatever the network jitter, and the tests
are deterministic. Only playback (waiting for the browser) uses the clock,
with a grace timeout in case the browser never confirms.

### One turn

1. The endpointer reports `SpeechEnded`. The utterance includes 300 ms of
   pre-roll and 200 ms of trailing silence.
2. `PROCESSING`: the utterance is transcribed in memory (`STTProvider.transcribe_samples`,
   no temporary file).
3. An empty transcript is ignored. A transcript that "looks unfinished" puts
   the turn in `_pending` and goes back to `LISTENING` for `incomplete_wait_ms`.
   If speech resumes, the audio is joined and transcribed again. If not, the
   stored text is answered.
4. `ConversationService.chat()` (Phase 2, unchanged behaviour) answers with
   the conversation's memory. Its new `before_commit` hook lets the engine
   withdraw the turn up to the moment it is saved.
5. The reply is split into sentences. Each is synthesized and sent as soon
   as it is ready, so sentence 1 plays while sentence 2 is generated. The
   state becomes `AI_SPEAKING` with the first audio.
6. When the browser confirms the last sentence ended, or the expected end +
   grace passed, the state is `LISTENING` again.

### Never talking over the customer

- **Speech starts during `PROCESSING`** (nothing played yet): the turn is
  *withdrawn*. Its task is cancelled if it has not started saving. If it was
  already saved, the exchange is deleted again
  (`ConversationStore.discard_exchange`). Its audio becomes the start of the
  next utterance. The next reply waits until the withdrawal is done.
- **Speech starts during `AI_SPEAKING`** (barge-in):
  - the endpointer is in strict mode while the AI talks (higher threshold,
    `barge_in_min_ms`);
  - the engine sends `stop_playback` and cancels the `CancellationToken`;
  - the Qwen3 provider checks that token in a forward pre-hook, so the
    generation loop stops within one step;
  - `ConversationStore.record_interruption` replaces the saved reply with the
    sentences the browser reported as started, and keeps the full reply in
    `meta.full_reply`;
  - the next turn's reply waits for that update, so its context matches what
    the customer heard.

### Memory

Unchanged from Phase 2: every voice turn is a normal exchange in a
`conversations` row (new channel value `voice`). The context window is
`AI_CONTEXT_MESSAGES`. A browser can reconnect with `conversation_id` to
continue.

### Event log

The `conversation_events` table has these columns:

| Column | Meaning |
| --- | --- |
| `position` | identity column, gives the order |
| `session_id` | |
| `conversation_id` | FK, cascade |
| `turn` | |
| `event_type` | |
| `state` | |
| `duration_ms` | |
| `data` | JSONB |

Event types:

- `session_started` / `session_ended`;
- `customer_speech_started` / `customer_speech_ended`;
- `stt_completed`, `no_words`, `waited_for_more`;
- `ai_response_received`;
- `tts_started` / `tts_completed`;
- `ai_interrupted`, `turn_withdrawn`;
- `customer_silent`;
- `playback_failed`, `playback_unconfirmed`;
- `unexpected_state`, `error`.

Events hold sizes, timings and codes, never the words. Writes are queued and
flushed every 0.5 s from a background task. A failed write is logged and
dropped; the conversation goes on.

### Limits of this design

- Turn detection is silence-based plus a word-list heuristic. There is no
  trained end-of-turn model.
- Whisper runs once per turn on the whole utterance (no partial transcripts
  while speaking).
- Interruption is decided on the server, so it adds a network hop and needs
  300 ms of speech. Echo is left to the browser's echo cancellation, plus the
  strict threshold; headphones are recommended.
- One process holds the sessions in memory (`CONV_MAX_SESSIONS`). The TTS
  model handles one generation at a time.

## Product knowledge / RAG (Phase 6)

```
app/knowledge/
  schemas.py     product, offer, FAQ, import, search and health models (validation)
  importers.py   JSON/CSV → products; PDF (pypdf), DOCX (python-docx), TXT/MD → document text
  text.py        cleaning, chunking, money masking, keyword tokens
  embeddings.py  OllamaEmbedder: POST /api/embed on OLLAMA_BASE_URL (bge-m3)
  index.py       VectorIndex: in-memory NumPy matrix of unit vectors + keyword scores
  facts.py       fact sheet from a product row: current price/offers/stock, or "needs confirming"
  service.py     KnowledgeService: CRUD, import, reindex, search, health (sync DB in threads)
  retriever.py   ProductKnowledgeRetriever: the Phase 2 KnowledgeRetriever interface
  runtime.py     wiring; the retriever is passed into the AI runtime at startup
```

### Two kinds of data

- **Authoritative**: price, currency, offers, stock. These are read from
  `products` when the question is asked and turned into a fact sheet. They
  are never embedded, so a stale vector cannot leak a stale price.
- **Searchable**: description, features, specifications, FAQs, limitations
  and imported documents. These become `knowledge_chunks` with embeddings.
  Search only decides *which* products and text are relevant.

### Vector storage

Phase 6 found no vector database in the project. Embeddings go into a
`real[]` column of PostgreSQL, which is already there. Similarity search
runs in process:

- `VectorIndex` holds one NumPy matrix of unit vectors;
- a query is one matrix-vector product;
- the index reloads when a cheap signature of the tables changes
  (counts + max timestamps), and writes in this process invalidate it.

This is fine up to tens of thousands of chunks. Past that, install pgvector
and replace `VectorIndex.search` with an SQL `ORDER BY embedding <=> :q`.
The interfaces stay the same.

Chunks remember their `embedding_model`. After a model change they count as
pending until reindexed, and vectors of a different model or dimension are
never compared.

### Retrieval → prompt → guardrails

`ConversationService._prepare` calls
`retrieve(text, conversation_id, history)`. A failure is logged and the turn
continues without knowledge. The retriever returns `KnowledgeSnippet`s of
three kinds:

| Kind | Content |
| --- | --- |
| `fact` | A fact sheet. It carries the exact prices, discount percentages and in-stock flag it allows. |
| `excerpt` | An FAQ or document chunk, amounts masked. |
| `note` | "Ask which product", or "nothing matches". |

`build_system_prompt` renders them in separate sections, so facts are never
mixed with explanations.

`VerifiedFacts.from_snippets` gives the `ResponseShaper` the allowed values.
Each sentence is checked against them, in streaming and in normal replies.
Without catalogue snippets the Phase 2 rules apply unchanged.

**Follow-ups.** The previous reply's `knowledge_sources` marks the *primary*
product. If the new message names no product, that product is used, and its
name is added to the search text of short or referring questions.

**Voice.** The Phase 5 engine calls the same `ConversationService.chat`, so
voice turns get the same knowledge and guardrails. Retrieval (~50 ms) runs
inside the AI step of the turn.

### Data model (Phase 6)

**products**

| Column | Notes |
| --- | --- |
| `id` | |
| `organization_id` | |
| `sku` | UNIQUE |
| `name` | |
| `name_key` | UNIQUE, lower-case |
| `category` | indexed |
| `description` | |
| `features` | JSONB |
| `specifications` | JSONB |
| `price` | numeric(12,2) |
| `currency` | |
| `price_updated_at` | |
| `offers` | JSONB |
| `stock_status` | enum |
| `stock_quantity` | |
| `stock_updated_at` | |
| `faqs` | JSONB |
| `limitations` | JSONB |
| `related` | JSONB |
| `is_active` | |
| `content_hash` | |
| timestamps | |

**knowledge_documents**

| Column | Notes |
| --- | --- |
| `id` | |
| `organization_id` | |
| `product_id` | FK, SET NULL |
| `title` | |
| `filename` | |
| `doc_type` | enum: pdf, docx, text |
| `content` | pages separated by `\f` |
| `content_hash` | indexed |
| `size_bytes` | |
| `pages` | |
| timestamps | |

**knowledge_chunks**

| Column | Notes |
| --- | --- |
| `id` | |
| `product_id` | FK, CASCADE |
| `document_id` | FK, CASCADE |
| `kind` | enum: overview, features, specifications, faq, limitations, document |
| `position` | |
| `page` | |
| `text` | |
| `embedding` | real[] |
| `embedding_model` | |
| `created_at` | |

## Sales intelligence (Phase 7)

`app/sales/` plugs into `ConversationService`: rules read the conversation, the catalogue
advisor picks products, the guardrails check the reply, and leads are stored after the turn.
See [SALES.md](SALES.md).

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
- **Speech to Text** (`/speech`) uploads through the `/api/stt/[...path]`
  proxy, which streams the body to the backend unchanged. The page can send
  a transcript to a Playground conversation; "Open in AI Playground" stores
  that conversation id where the Playground looks for it.
- **Text to Speech** (`/voice`) calls `/api/tts/[...path]`. It plays and
  downloads the returned audio from a `blob:` URL. Accent and gender choices
  the model lacks are shown disabled as "not available".
- **Live Conversation** (`/conversation`) opens a WebSocket straight to the
  backend, because Next.js route handlers cannot proxy WebSockets.
  `/api/realtime/config` gives the address from `BACKEND_PUBLIC_URL`.
  `public/worklets/pcm-capture.js` (an AudioWorklet) downsamples the
  microphone to 16 kHz 16-bit PCM in 64 ms pieces. `VoiceClient` plays the
  WAV sentences in order, reports start/end of each, and drops everything
  queued on `stop_playback`.
- **Products** (`/products`) uses the `/api/products/[[...path]]` and
  `/api/knowledge/[...path]` proxies. Imports stream through unchanged. The
  page lists and edits products, imports files, and shows the knowledge
  health. Its search box shows exactly the facts and text the agent would be
  given. The AI Playground marks replies that used the catalogue ("From
  catalogue: …").
- No sample data, fake metrics or simulated calls are shown anywhere.

## Extension points for later phases

| Need | Where it goes |
| ---- | ------------- |
| Larger catalogues | pgvector for `knowledge_chunks.embedding`; replace `VectorIndex.search` with SQL |
| Another embedding model | set `KNOWLEDGE_EMBEDDING_MODEL` (any Ollama embedding model) and reindex with `force` |
| Scanned PDFs | an OCR step in `importers.parse_document` |
| Per-tenant catalogues | `organization_id` is already on products and documents; filter in `KnowledgeService` once authentication exists |
| Another LLM backend | a new `LLMProvider` in `app/ai/providers/`, selected by `AI_PROVIDER` |
| Another telephony provider | a `TelephonyProvider` in `app/telephony/providers/`, selected by `TELEPHONY_PROVIDER` (see [TELEPHONY.md](TELEPHONY.md)) |
| Lower latency | a faster or GPU TTS behind `TTSProvider`; start TTS from `chat_stream()` sentences; a streaming STT behind `Transcriber` |
| Better end-of-turn detection | replace `looks_incomplete()` / the `Endpointer` rules with a trained turn-detection model |
| Another TTS engine | a new `TTSProvider` in `app/tts/providers/`, selected by `TTS_PROVIDER`; list only voices verified on that model |
| Live call transcription | implement `STTProvider.open_stream()` / `StreamingSession` in `app/stt/providers/` |
| Another STT engine | a new `STTProvider`, selected by `STT_PROVIDER` in `app/stt/runtime.py` |
| New REST resource | `models/` + migration, `schemas/`, `services/`, `api/v1/endpoints/`, register in `api/v1/router.py` |
| New external service (LLM, STT, TTS, telephony) | a client under `services/` and its settings in `core/config.py`. Add a component to the health report only once it really exists. |
| Background or real-time work (calls, streaming audio) | a separate worker or media service in `docker-compose.yml` on the same network |
| New dashboard module | replace the placeholder by adding `src/app/<slug>/page.tsx`. It takes precedence over `[module]`. |

## Login and CRM (Phase 9)

`app/auth/` holds users, sessions and roles; `app/auth/deps.py` gives endpoints the signed-in user.
`app/crm/service.py` is everything users do, and the only place that decides what they may see
(`visible`). `app/crm/sync.py` enters finished calls: `CallService` calls it after each call, and a
background pass (`app/crm/runtime.py`) catches up on missed ones. `leads.status` stays the Phase 7
result of the conversations; `leads.pipeline_status` is where the team stands. The browser talks to
`/api/auth` and `/api/crm` on the Next.js server, which keeps the token in an httpOnly cookie.
Details: [CRM.md](CRM.md).

## Analytics (Phase 10)

`app/analytics/` only reads: `filters.py` (checked parameters, periods in the business time
zone), `service.py` (SQL aggregates, limited by `crm.service.visible`), `reports.py` (rows, CSV,
Excel). The frontend draws its charts as SVG without a chart library
(`components/analytics/charts.tsx`). Details: [ANALYTICS.md](ANALYTICS.md).

## Access control and streamed speech (Phase 11)

**Access.** `app/auth/access.py` guards the AI, STT, TTS, realtime, product and knowledge routers.
`Access` accepts a signed-in user or the `X-API-Key` of the call endpoints; `Editor` (catalogue
changes, reindex) refuses sales representatives. `/health` stays open for monitoring. A browser
cannot send a header with a WebSocket, so the page first gets a ticket (`POST /realtime/ticket`),
valid once and for 60 s. Tickets live in the memory of the one backend process. The Next.js proxies
add the session token from the httpOnly cookie and refuse requests from other websites.

**Streamed speech.** On a GPU `qwen3_provider._Pieces` reads the model's 80 ms frames while they
are generated and decodes the first 12, then every 8. `TTSService.stream` cuts the pieces at quiet
moments on 20 ms boundaries, and `VoiceSession` sends them (`EngineConfig.stream_speech`, set for
phone calls only). Pieces that arrive too late are logged as `speech_gap`. The browser conversation
still gets whole sentences. `TTS_STREAMING=false` turns it off.

## Production deployment (Phase 12)

Full guide: [DEPLOYMENT.md](DEPLOYMENT.md). What changed in the code:

- `app/core/metrics.py`: `GET /metrics` (Prometheus). Request counts and timings by route
  template, and at every scrape the health of the database, Ollama, STT, TTS, VAD and the
  telephony provider, plus calls that ended in the last 15 minutes by status. No customer data.
  The production proxy does not pass `/metrics` on. `METRICS_ENABLED=false` removes it.
- `OLLAMA_API_KEY`: sent as a Bearer token to a remote Ollama behind `deploy/ai-gateway`.
- `app/database/migrate.py` replaces `alembic upgrade head` at container start: when the
  database is newer than the code (a rollback), migrations are skipped instead of failing.
- In production the backend refuses placeholder values in any secret and `CORS_ORIGINS=*`.
- `backend/Dockerfile` target `production-gpu`: PyTorch CUDA 12.6, Qwen3-TTS and GPU
  faster-whisper (which uses PyTorch's cuBLAS/cuDNN). Models are mounted, not built in.

Outside the code: `docker-compose.prod.yml` (nginx + Let's Encrypt, backups, Prometheus,
Alertmanager, exporters), `docker-compose.gpu.yml`, `deploy/`, `scripts/prod/`, `.github/workflows/`.
