"""Shared test fixtures.

Tests marked `db` need a reachable PostgreSQL at DATABASE_URL (from the
environment or the repository `.env`). Run `pytest -m "not db"` to skip them.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# Must be set before `app.main` is imported (it builds the app at import time).
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-at-least-32-characters")
os.environ.setdefault("LOG_JSON", "false")
# Never contact a real model server during app startup in tests.
os.environ["AI_PRELOAD_MODEL"] = "false"
os.environ["STT_PRELOAD_MODEL"] = "false"
os.environ["TTS_PRELOAD_MODEL"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
