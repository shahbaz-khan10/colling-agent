"""Configuration validation. These tests ignore `.env` files and the real
environment so they are deterministic on any machine."""

from __future__ import annotations

import pytest

from app.core.config import ConfigurationError, Settings, load_settings

VALID_URL = "postgresql+psycopg://user:pass@localhost:5432/db"
VALID_KEY = "x" * 32


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SECRET_KEY", "DATABASE_URL", "APP_ENV", "CORS_ORIGINS", "LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)


def _load(**overrides: object) -> Settings:
    return load_settings(_env_file=None, **overrides)


def test_valid_configuration_loads() -> None:
    settings = _load(secret_key=VALID_KEY, database_url=VALID_URL)
    assert settings.app_env == "development"
    assert settings.database_url.get_secret_value() == VALID_URL


def test_missing_required_variables_give_readable_error() -> None:
    with pytest.raises(ConfigurationError) as exc_info:
        _load()
    message = str(exc_info.value)
    assert "SECRET_KEY: required environment variable is not set" in message
    assert "DATABASE_URL: required environment variable is not set" in message
    assert ".env.example" in message


def test_short_secret_key_is_rejected() -> None:
    with pytest.raises(ConfigurationError, match="SECRET_KEY: must be at least 32 characters long"):
        _load(secret_key="too-short", database_url=VALID_URL)


def test_placeholder_secret_key_is_rejected_in_production_only() -> None:
    placeholder = "change-me-to-a-long-random-string-of-at-least-32-chars"
    assert _load(secret_key=placeholder, database_url=VALID_URL).app_env == "development"
    with pytest.raises(ConfigurationError, match="placeholder value"):
        _load(secret_key=placeholder, database_url=VALID_URL, app_env="production")


def test_non_postgres_database_url_is_rejected() -> None:
    with pytest.raises(ConfigurationError, match="DATABASE_URL: .*PostgreSQL"):
        _load(secret_key=VALID_KEY, database_url="sqlite:///./app.db")


def test_plain_postgresql_scheme_is_upgraded_to_psycopg_driver() -> None:
    settings = _load(secret_key=VALID_KEY, database_url="postgresql://u:p@h:5432/d")
    assert settings.database_url.get_secret_value() == "postgresql+psycopg://u:p@h:5432/d"


def test_invalid_app_env_is_rejected() -> None:
    with pytest.raises(ConfigurationError, match="APP_ENV"):
        _load(secret_key=VALID_KEY, database_url=VALID_URL, app_env="prod")


def test_cors_origins_are_split_and_normalised() -> None:
    settings = _load(
        secret_key=VALID_KEY,
        database_url=VALID_URL,
        cors_origins=" http://a.test/ , http://b.test ,, ",
    )
    assert settings.cors_origin_list == ["http://a.test", "http://b.test"]


def test_secrets_are_masked_in_repr() -> None:
    settings = _load(secret_key=VALID_KEY, database_url=VALID_URL)
    assert VALID_KEY not in repr(settings)
    assert "pass@" not in repr(settings)
