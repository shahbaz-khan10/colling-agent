"""Application configuration.

All settings come from environment variables (optionally loaded from a `.env`
file). Required values have no defaults, so a missing variable fails fast at
startup with a readable message instead of a stack trace deep in the app.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    ai_assistant_name: str = Field(default="", max_length=60)
    ai_company_name: str = Field(default="", max_length=100)
    ai_english_variant: Literal["american", "british"] = "american"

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
    stt_beam_size: int = Field(default=5, ge=1, le=10)
    stt_vad_filter: bool = True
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

    @field_validator("stt_language")
    @classmethod
    def _validate_stt_language(cls, value: str) -> str:
        value = value.strip().lower()
        if value != "auto" and not value.isalpha():
            raise ValueError('must be "auto" or a language code such as "en"')
        return value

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
        if self.app_env == "production" and "change-me" in self.secret_key.get_secret_value():
            raise ValueError("SECRET_KEY still has the placeholder value from .env.example")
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
