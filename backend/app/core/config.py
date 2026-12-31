"""Application configuration.

All settings come from environment variables (optionally loaded from a `.env`
file). Required values have no defaults, so a missing variable fails fast at
startup with a readable message instead of a stack trace deep in the app.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.hours import parse_weekly_hours

# backend/app/core/config.py -> repository root is three parents above `app`.
_BACKEND_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = _BACKEND_DIR.parent

APP_VERSION = "0.1.0"
API_V1_PREFIX = "/api/v1"


class ConfigurationError(RuntimeError):
    """Raised when the environment does not provide a valid configuration."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Later files win; real environment variables always win over files.
        env_file=(_REPO_ROOT / ".env", _BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "AI Sales Calling Agent"

    # Required secrets / connection strings: no defaults on purpose.
    secret_key: SecretStr
    database_url: SecretStr

    frontend_url: str = "http://localhost:3000"
    backend_url: str = "http://localhost:8000"
    # Comma-separated list of allowed browser origins.
    cors_origins: str = "http://localhost:3000"

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = True
    # GET /metrics for Prometheus: counts and timings only, never customer data. The
    # production proxy does not pass it on; only the monitoring network reaches it.
    metrics_enabled: bool = True

    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)

    # --- AI brain (Phase 2) ---------------------------------------------------
    ai_provider: Literal["ollama"] = "ollama"
    # Inside Docker this must NOT be localhost (that is the container itself);
    # docker-compose.yml sets it to http://host.docker.internal:11434.
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = Field(default="qwen3.5:4b-q4_K_M", min_length=1)
    ollama_timeout: float = Field(default=60.0, gt=0, le=600)
    ollama_connect_timeout: float = Field(default=10.0, gt=0, le=120)
    # How long Ollama keeps the model in memory after a request (Ollama syntax, e.g. "10m", "-1").
    ollama_keep_alive: str = "10m"
    ollama_max_retries: int = Field(default=2, ge=0, le=5)
    # Ollama has no sign-in of its own. When it runs on another (GPU) server behind the
    # gateway in deploy/ai-gateway, this key is sent as "Authorization: Bearer <key>".
    ollama_api_key: SecretStr | None = None

    ai_temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    ai_top_p: float = Field(default=0.9, gt=0.0, le=1.0)
    ai_max_tokens: int = Field(default=256, ge=16, le=4096)
    # Model context window requested from Ollama. Larger = more memory.
    ai_num_ctx: int = Field(default=8192, ge=1024, le=131072)
    # How many previous messages (user + assistant) are sent with each request.
    ai_context_messages: int = Field(default=12, ge=0, le=100)
    ai_streaming_enabled: bool = True
    # Reasoning ("thinking") adds seconds of latency; only sent to models that support it.
    ai_enable_thinking: bool = False
    # Load the model into memory at startup (never downloads it).
    ai_preload_model: bool = True
    ai_max_input_chars: int = Field(default=2000, ge=50, le=20000)

    # Spoken-response limits (phone mode). Replies are cut at a sentence boundary.
    ai_phone_max_sentences: int = Field(default=3, ge=1, le=10)
    ai_phone_max_chars: int = Field(default=350, ge=60, le=2000)

    # Persona
    # Who the AI says it is. Left empty, the defaults below are used.
    ai_assistant_name: str = Field(default="John", max_length=60)
    # The name it gives when it introduces itself in Urdu or Roman Urdu. Empty: the name above.
    ai_assistant_name_urdu: str = Field(default="Ali", max_length=60)
    ai_company_name: str = Field(default="SK Company", max_length=100)
    # Said in the opening of a sales call: "We're a {this}." e.g. "car dealership in Lahore". Empty: not said.
    ai_business_description: str = Field(default="", max_length=120)
    ai_english_variant: Literal["american", "british"] = "american"
    # The language John starts a call in: "en" English, "roman_ur" Roman Urdu. Either way he follows
    # the customer: one clear Roman Urdu message switches to it, two clear English ones switch back.
    ai_call_language: Literal["en", "roman_ur"] = "en"

    # --- Speech-to-text (Phase 3) ----------------------------------------------
    stt_provider: Literal["faster_whisper"] = "faster_whisper"
    # A faster-whisper size name (tiny, base, small, medium, large-v3, small.en, ...),
    # a Hugging Face repo id with a CTranslate2 model, or a local model directory.
    stt_model: str = Field(default="small", min_length=1)
    stt_device: Literal["auto", "cpu", "cuda"] = "auto"
    stt_compute_type: Literal[
        "default", "auto", "int8", "int8_float16", "int8_float32", "int8_bfloat16",
        "int16", "float16", "bfloat16", "float32",
    ] = "int8"
    # "auto" = detect the spoken language; otherwise an ISO code such as "en".
    stt_language: str = Field(default="en", min_length=2, max_length=8)
    # On a phone call in Roman Urdu: the language Whisper listens for instead ("" = STT_LANGUAGE).
    # "hi" writes spoken Urdu in Devanagari, which is turned into Roman Urdu letter by letter.
    telephony_stt_language_urdu: str = Field(default="", max_length=8)
    stt_beam_size: int = Field(default=5, ge=1, le=10)
    stt_vad_filter: bool = True
    # A live utterance whose words average below this log-probability is "unclear": the customer is
    # asked to say it again instead of the AI answering a guess (Whisper's own threshold is -1.0).
    stt_unclear_logprob: float = Field(default=-1.0, ge=-5.0, le=0.0)
    # Save every live utterance (16 kHz WAV + what was heard) in this folder, for accuracy testing
    # with recordings the speakers agreed to. OFF unless BOTH are set: the folder, and
    # STT_CAPTURE_CONSENT=true to confirm every speaker agreed. Never inside the web frontend.
    stt_capture_dir: str = ""
    stt_capture_consent: bool = False
    # Opt-in retention: recordings older than this many days are removed while capturing. 0 = keep
    # everything (nothing is ever deleted unless this is set).
    stt_capture_retention_days: int = Field(default=0, ge=0, le=3650)
    # Live calls: words given to the speech model up front so it hears them correctly. The names of the
    # active products are added to it.
    # Extra words for live speech recognition, before the product names. Empty by default: on noisy
    # phone audio a sentence here was copied into what the customer "said" ("Honda car?" became
    # "Honda car, what is the price?"); the product names alone measured better (tests/stt_eval).
    stt_prompt: str = Field(default="", max_length=600)
    # Where models are stored and looked up. Relative paths are resolved from
    # the repository root. Models are only downloaded by an explicit command.
    stt_model_dir: str = "models/stt"
    stt_cpu_threads: int = Field(default=0, ge=0, le=64)
    stt_max_file_mb: float = Field(default=25.0, gt=0, le=500)
    stt_max_duration_seconds: float = Field(default=600.0, gt=0, le=7200)
    # Transcriptions running at the same time (each uses CPU/GPU memory).
    stt_max_concurrency: int = Field(default=1, ge=1, le=8)
    # Load the model at startup if it is already downloaded (never downloads).
    stt_preload_model: bool = True

    # --- Text-to-speech (Phase 4) -----------------------------------------------
    tts_provider: Literal["qwen3", "cosyvoice3"] = "qwen3"
    # Folder name under TTS_MODEL_DIR, or an absolute path to a model folder.
    tts_model: str = Field(default="Qwen3-TTS-12Hz-0.6B-CustomVoice", min_length=1)
    tts_model_dir: str = "models/tts"
    tts_device: Literal["auto", "cpu", "cuda"] = "auto"
    # auto = float32 on CPU, bfloat16 on GPU.
    tts_dtype: Literal["auto", "float32", "bfloat16", "float16"] = "auto"
    tts_cpu_threads: int = Field(default=0, ge=0, le=64)
    tts_default_voice: str = Field(default="aiden", min_length=1, max_length=64)
    tts_default_speed: float = Field(default=1.0, ge=0.8, le=1.25)
    tts_default_format: Literal["wav", "mp3", "pcm"] = "wav"
    # Output sample rate; the model's native rate is used when 0.
    tts_sample_rate: int = Field(default=0, ge=0, le=48_000)
    tts_max_text_chars: int = Field(default=1000, ge=10, le=5000)
    # Long text is synthesized in chunks of whole sentences up to this length.
    tts_chunk_max_chars: int = Field(default=300, ge=50, le=1000)
    tts_sentence_pause_ms: int = Field(default=180, ge=0, le=1000)
    # Phone calls hear the start of a sentence while the rest is being generated (GPU only).
    tts_streaming: bool = True
    tts_timeout_seconds: float = Field(default=180.0, gt=0, le=1800)
    tts_max_concurrency: int = Field(default=1, ge=1, le=4)
    # Load the model at startup if it is already downloaded (never downloads).
    tts_preload_model: bool = False
    # The voice for calls in Roman Urdu. "azure": Pakistani Urdu neural voices (cloud, needs
    # AZURE_SPEECH_KEY/REGION); "edge": the same voices, free and keyless but unofficial;
    # "kokoro": Kokoro-82M on the CPU (files in TTS_URDU_MODEL_DIR); "auto": Azure when its key
    # is set, else Edge, else Kokoro; "none": the main TTS reads it. Kokoro, when installed, is
    # behind Azure and Edge: a sentence they cannot make is spoken by it.
    tts_urdu_provider: Literal["auto", "omnivoice", "azure", "edge", "kokoro", "none"] = "auto"
    # "omnivoice": the local OmniVoice server (tools/omnivoice_server.py), one fixed voice "Ali".
    tts_omnivoice_url: str = Field(default="http://127.0.0.1:8770", max_length=200)
    # The server says one sentence at a time: at startup the call phrases wait in line for it.
    tts_omnivoice_timeout_s: float = Field(default=45.0, gt=0, le=300)
    tts_urdu_model_dir: str = "models/tts/kokoro-v1.0"
    # "" = the provider's first voice (Azure/Edge: ur-pk-asadneural, Kokoro: hm_omega).
    tts_urdu_voice: str = Field(default="", max_length=64)
    azure_speech_key: SecretStr | None = None
    azure_speech_region: str = Field(default="", max_length=40)

    # --- Real-time conversation (Phase 5) ------------------------------------------
    # Voice activity detection (Silero VAD, bundled with faster-whisper).
    conv_vad_threshold: float = Field(default=0.5, gt=0, lt=1)  # speech probability to start
    conv_vad_neg_threshold: float = Field(default=0.35, gt=0, lt=1)  # below this counts as silence
    # Speech must last this long to count as the customer talking (filters clicks/coughs).
    conv_min_speech_ms: int = Field(default=250, ge=60, le=2000)
    # Silence that ends the customer's turn. Shorter pauses are treated as thinking pauses.
    conv_end_silence_ms: int = Field(default=800, ge=200, le=5000)
    # Audio kept from just before speech was detected, so first syllables are not cut.
    conv_pre_roll_ms: int = Field(default=300, ge=0, le=1000)
    # Hard limit on one customer turn; the turn is closed after this.
    conv_max_utterance_s: float = Field(default=30.0, ge=3, le=120)
    # Barge-in: customer speech must last this long while the AI talks (filters echo/noise).
    conv_barge_in_min_ms: int = Field(default=300, ge=100, le=2000)
    conv_barge_in_threshold: float = Field(default=0.6, gt=0, lt=1)
    # If the transcript looks unfinished ("...and the"), wait this much longer for the rest.
    conv_semantic_endpointing: bool = True
    conv_incomplete_wait_ms: int = Field(default=1200, ge=0, le=5000)
    # Optional pause before the AI answers (0 = answer as soon as ready).
    conv_response_delay_ms: int = Field(default=0, ge=0, le=2000)
    # Limit for transcription + AI reply of one turn.
    conv_response_timeout_s: float = Field(default=30.0, ge=2, le=300)
    # Customer silence after the AI finished: check in, then stop listening.
    conv_silence_timeout_s: float = Field(default=10.0, ge=2, le=120)
    conv_max_reprompts: int = Field(default=1, ge=0, le=5)
    conv_reprompt_text: str = Field(default="Sorry, are you still there?", max_length=200)
    conv_error_text: str = Field(
        default="Sorry, I didn't catch that. Could you say it again?", max_length=200
    )
    conv_ai_error_text: str = Field(
        default="Sorry, I'm having a little trouble right now. Could you say that again?", max_length=200
    )
    # When speech recognition is unsure, ask once instead of answering a guess.
    conv_clarify_unclear: bool = True
    # Phone calls: lock onto the customer's voice and treat other voices in the room (a TV,
    # another person) as not the customer. "ask": ask if they said something; "ignore": do not
    # answer them; "off": every voice is the customer. See app.stt.speaker.
    telephony_speaker_lock: Literal["off", "ask", "ignore"] = "off"
    # Measured on a real Bluetooth phone call: the customer's own messages scored 0.47-0.67.
    speaker_lock_threshold: float = Field(default=0.40, ge=0.2, le=0.95)
    speaker_model_path: str = "models/stt/wespeaker/voxceleb_resnet34_LM.onnx"
    conv_clarify_text: str = Field(
        default="Sorry, I didn't catch that clearly. Could you say it again?", max_length=200
    )
    # If the client never confirms playback, assume it ended after audio length + this.
    conv_playback_grace_s: float = Field(default=3.0, ge=0.5, le=30)
    # Phone calls: once the first sentence of a reply is written, wait up to this long for the
    # rest before speaking. The model and the voice share one GPU; speaking while the model
    # still writes slows both, and the voice then falls behind and stutters. 0: speak at once.
    telephony_reply_gather_ms: int = Field(default=1200, ge=0, le=5000)
    conv_max_sessions: int = Field(default=2, ge=1, le=20)

    # --- Product knowledge / RAG (Phase 6) ------------------------------------------
    # Embedding model served by the same Ollama (OLLAMA_BASE_URL). Never downloaded
    # automatically: `ollama pull bge-m3`.
    knowledge_enabled: bool = True
    knowledge_embedding_model: str = Field(default="bge-m3", min_length=1)
    knowledge_embedding_timeout: float = Field(default=30.0, gt=0, le=600)
    knowledge_embedding_batch: int = Field(default=16, ge=1, le=256)
    # Chunks returned by a search, and products whose catalogue facts go to the model.
    knowledge_top_k: int = Field(default=5, ge=1, le=20)
    knowledge_max_products: int = Field(default=3, ge=1, le=10)
    # Cosine similarity a chunk needs to count as relevant (depends on the model).
    knowledge_min_score: float = Field(default=0.45, ge=0, le=1)
    knowledge_chunk_chars: int = Field(default=700, ge=200, le=4000)
    # Prices / stock confirmed longer ago than this are not quoted as current.
    knowledge_price_max_age_days: int = Field(default=90, ge=1, le=3650)
    knowledge_stock_max_age_days: int = Field(default=7, ge=1, le=3650)
    knowledge_default_currency: str = Field(default="USD", min_length=3, max_length=3)
    knowledge_max_import_mb: float = Field(default=10.0, gt=0, le=200)
    knowledge_max_import_rows: int = Field(default=2000, ge=1, le=100_000)

    # --- Sales intelligence (Phase 7) ----------------------------------------------------
    sales_enabled: bool = True
    # JSON with stages, objection guidance and score weights; relative to the repository root.
    # Empty = the built-in playbook. See config/sales_playbook.example.json.
    # Closing: the AI arranges a visit (test drive) or a callback. A visit is called "booked" only
    # inside SALES_VISIT_HOURS and while a slot is free; without hours it is passed to the team
    # as a request, never promised.
    sales_closing_enabled: bool = True
    # Empty: each product's sales strategy names its visit (test drive, demo, viewing, trial class).
    sales_visit_label: str = Field(default="", max_length=40)
    sales_visit_hours: str = ""  # e.g. "Mon-Sat 10:00-18:00"
    sales_visit_slots_per_hour: int = Field(default=2, ge=1, le=50)
    sales_playbook_file: str = ""
    # After a phone call, let the language model summarise it (when no other call is active).
    sales_analyze_after_call: bool = True

    # --- Login and CRM (Phase 9) ------------------------------------------------------
    auth_session_hours: float = Field(default=12, gt=0, le=720)
    # Which organization (slug) owns phone calls. Empty = the only one that exists.
    crm_organization: str = Field(default="", max_length=100)
    # Enter calls in the CRM that were missed (restart, no user yet), and apply the retention rule.
    crm_background: bool = True
    # A customer who asked for a person gets a follow-up due after this many hours.
    crm_follow_up_hours: int = Field(default=24, ge=1, le=720)
    # Customers without any contact for this long are erased, with their transcripts. 0 = never.
    crm_retention_days: int = Field(default=0, ge=0, le=36500)

    # --- Telephony (Phase 8) ----------------------------------------------------------
    # none = no phone calls; the rest of the application is unaffected.
    telephony_provider: Literal["none", "asterisk", "twilio"] = "none"
    # Every call endpoint needs this in the X-API-Key header. Without it they stay closed.
    telephony_api_key: SecretStr | None = None
    # Our number, shown to the customer (E.164). It must belong to the trunk/account.
    telephony_caller_id: str = Field(default="", max_length=20)
    telephony_default_region: str = Field(default="PK", min_length=2, max_length=2)
    # Countries that may be called: protects against expensive fraud and mistakes.
    telephony_allowed_countries: str = "PK"
    # Internal SIP extensions that may be called like a number (softphones, simulated phones).
    telephony_test_extensions: str = ""
    # People who take over calls: numbers or SIP extensions; the first is the default.
    telephony_handoff_targets: str = ""
    telephony_handoff_timeout_s: int = Field(default=25, ge=5, le=120)
    telephony_ring_timeout_s: int = Field(default=30, ge=5, le=120)
    telephony_max_call_minutes: float = Field(default=15, gt=0, le=240)
    telephony_calls_per_minute: int = Field(default=5, ge=1, le=600)
    telephony_max_attempts_per_day: int = Field(default=3, ge=1, le=100)  # per number
    telephony_timezone: str = "Asia/Karachi"
    # "Mon-Fri 09:00-18:00, Sat 10:00-14:00"; empty = always.
    telephony_outbound_hours: str = "Mon-Sat 09:00-20:00"
    telephony_business_hours: str = ""
    # Spoken first on every call, and cannot be interrupted. Must say it is an AI.
    telephony_outbound_greeting: str = Field(
        default="Hello, this is an AI assistant calling from {company}. "
        "If you don't want these calls, just tell me.",
        max_length=300,
    )
    telephony_inbound_greeting: str = Field(
        default="Hello, you're speaking with an AI assistant. How can I help you?", max_length=300
    )
    telephony_closed_message: str = Field(
        default="Hello, this is an automated AI assistant. We're closed right now. "
        "Please call again during our business hours. Goodbye.",
        max_length=300,
    )
    # Said when an answer takes longer than this, so the line is not dead (0 = never).
    # Only a slow answer gets one, and never two turns in a row. 0 = never.
    telephony_filler_after_ms: int = Field(default=2500, ge=0, le=20_000)
    # Phone calls answer sooner after the customer stops (a pause that turns out to be mid-sentence
    # is merged with what follows), and the customer can cut in with a short, quieter phrase.
    telephony_end_silence_ms: int = Field(default=500, ge=200, le=5000)
    telephony_barge_in_threshold: float = Field(default=0.5, gt=0, lt=1)
    telephony_barge_in_min_ms: int = Field(default=200, ge=100, le=2000)
    telephony_filler_text: str = Field(default="One moment, please.", max_length=100)
    # More fillers, separated by "|", taken in turn so the same words are not heard every time.
    telephony_filler_more: str = Field(default="Sure, let me check that.|Let me see.", max_length=300)
    # A silent customer on the phone: asked once after this long, then the call ends politely.
    telephony_silence_timeout_s: float = Field(default=6.0, ge=2, le=120)
    telephony_silence_goodbye: str = Field(
        default="It seems now isn't a good time, so I'll let you go. You're welcome to call us back whenever it suits you. Goodbye.",
        max_length=300,
    )
    # Said when the customer still could not be understood after being asked to repeat once.
    telephony_unclear_again_text: str = Field(
        default="I'm sorry, the line isn't very clear. If it's easier, just say call me back, and a colleague will call you.",
        max_length=300,
    )
    telephony_recording_enabled: bool = False
    telephony_recording_retention_days: int = Field(default=30, ge=1, le=3650)

    asterisk_ari_url: str = "http://127.0.0.1:8088"
    asterisk_ari_username: str = "sales-agent"
    asterisk_ari_password: SecretStr | None = None
    asterisk_ari_app: str = Field(default="sales-agent", pattern=r"^[A-Za-z0-9_-]{1,40}$")

    twilio_account_sid: str = ""
    twilio_auth_token: SecretStr | None = None
    # Public https address of this backend, for Twilio's webhooks and audio.
    telephony_public_url: str = ""

    @field_validator("telephony_api_key")
    @classmethod
    def _validate_telephony_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value():
            return None
        if len(value.get_secret_value()) < 24:
            raise ValueError("must be at least 24 characters long")
        return value

    @field_validator("telephony_outbound_hours", "telephony_business_hours")
    @classmethod
    def _validate_hours(cls, value: str) -> str:
        parse_weekly_hours(value)
        return value

    @field_validator("sales_visit_hours")
    @classmethod
    def _validate_visit_hours(cls, value: str) -> str:
        from app.core.hours import parse_weekly_hours

        parse_weekly_hours(value)
        return value

    @field_validator("telephony_timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("must be a time zone name such as Asia/Karachi") from None
        return value

    @field_validator("telephony_outbound_greeting", "telephony_inbound_greeting", "telephony_closed_message")
    @classmethod
    def _validate_greeting(cls, value: str) -> str:
        if not re.search(r"\b(AI|A\.I\.|artificial intelligence)(?!\w)", value):
            raise ValueError("must tell the caller that they are talking to an AI")
        return value

    @model_validator(mode="after")
    def _telephony_credentials(self) -> Settings:
        if self.telephony_provider == "asterisk" and not (
            self.asterisk_ari_password and self.asterisk_ari_password.get_secret_value()
        ):
            raise ValueError("ASTERISK_ARI_PASSWORD is required when TELEPHONY_PROVIDER=asterisk")
        if self.telephony_provider == "twilio":
            if not (self.twilio_account_sid and self.twilio_auth_token and self.twilio_auth_token.get_secret_value()):
                raise ValueError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN are required when TELEPHONY_PROVIDER=twilio")
            if not self.telephony_public_url.startswith("https://"):
                raise ValueError("TELEPHONY_PUBLIC_URL must be a public https:// address when TELEPHONY_PROVIDER=twilio")
        return self

    @field_validator("knowledge_default_currency")
    @classmethod
    def _validate_currency(cls, value: str) -> str:
        value = value.strip().upper()
        if not value.isalpha():
            raise ValueError("must be a three-letter currency code such as USD")
        return value

    @field_validator("tts_sample_rate")
    @classmethod
    def _validate_tts_rate(cls, value: int) -> int:
        if value not in (0, 8000, 16000, 22050, 24000, 44100, 48000):
            raise ValueError("must be 0 (model rate) or one of 8000, 16000, 22050, 24000, 44100, 48000")
        return value

    @property
    def tts_model_path(self) -> Path:
        model = Path(self.tts_model)
        if model.is_absolute():
            return model
        base = Path(self.tts_model_dir)
        base = base if base.is_absolute() else _REPO_ROOT / base
        return base / self.tts_model

    @field_validator("stt_language", "telephony_stt_language_urdu")
    @classmethod
    def _validate_stt_language(cls, value: str, info: Any) -> str:
        value = value.strip().lower()
        if info.field_name == "telephony_stt_language_urdu" and value == "":
            return value
        if value != "auto" and not value.isalpha():
            raise ValueError('must be "auto" or a language code such as "en"')
        return value

    @property
    def stt_capture_path(self) -> Path | None:
        """STT_CAPTURE_DIR, relative paths from the repository root; None when capturing is off.

        Off without explicit consent, and never in a folder the web frontend serves."""
        if not self.stt_capture_dir.strip() or not self.stt_capture_consent:
            return None
        path = Path(self.stt_capture_dir.strip())
        path = (path if path.is_absolute() else _REPO_ROOT / path).resolve()
        if path.is_relative_to((_REPO_ROOT / "frontend").resolve()):
            return None
        return path

    @property
    def stt_model_path(self) -> Path:
        path = Path(self.stt_model_dir)
        return path if path.is_absolute() else _REPO_ROOT / path

    @field_validator("ollama_base_url")
    @classmethod
    def _validate_ollama_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://, e.g. http://localhost:11434")
        return value.rstrip("/")

    @field_validator("secret_key")
    @classmethod
    def _validate_secret_key(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("must be at least 32 characters long")
        return value

    @model_validator(mode="after")
    def _reject_placeholder_secrets_in_production(self) -> Settings:
        if self.app_env != "production":
            return self
        secrets_ = {
            "SECRET_KEY": self.secret_key,
            "DATABASE_URL": self.database_url,
            "TELEPHONY_API_KEY": self.telephony_api_key,
            "ASTERISK_ARI_PASSWORD": self.asterisk_ari_password,
            "OLLAMA_API_KEY": self.ollama_api_key,
        }
        for name, value in secrets_.items():
            if value is not None and "change-me" in value.get_secret_value():
                raise ValueError(f"{name} still has the placeholder value from .env.example")
        if "*" in self.cors_origin_list:
            raise ValueError("CORS_ORIGINS must list the real origins in production, not *")
        return self

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if not raw.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError(
                "must be a PostgreSQL URL, e.g. "
                "postgresql+psycopg://user:password@host:5432/dbname"
            )
        # Make sure SQLAlchemy uses psycopg 3 (the installed driver).
        if raw.startswith("postgresql://"):
            raw = "postgresql+psycopg://" + raw[len("postgresql://") :]
        return SecretStr(raw)

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def app_version(self) -> str:
        return APP_VERSION

    @property
    def api_v1_prefix(self) -> str:
        return API_V1_PREFIX


def _format_validation_error(exc: ValidationError) -> str:
    lines = ["Invalid or missing configuration:"]
    for err in exc.errors():
        field = ".".join(str(p) for p in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        if not field:  # cross-field (model-level) validation error
            lines.append(f"  - {msg}")
        elif err["type"] == "missing":
            lines.append(f"  - {field.upper()}: required environment variable is not set")
        else:
            lines.append(f"  - {field.upper()}: {msg}")
    lines.append("Copy .env.example to .env and fill in the values (see README.md).")
    return "\n".join(lines)


def load_settings(**overrides: object) -> Settings:
    """Build settings, converting validation errors into a readable message."""
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        raise ConfigurationError(_format_validation_error(exc)) from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
