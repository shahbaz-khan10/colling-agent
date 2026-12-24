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
os.environ["SALES_ANALYZE_AFTER_CALL"] = "false"  # it would use up scripted model replies
# Never connect to a real telephone system either.
os.environ["TELEPHONY_PROVIDER"] = "none"
# No background work on real customer data; the CRM tests call it themselves.
os.environ["CRM_BACKGROUND"] = "false"
# A business's own tuning in .env would change what the tests expect.
os.environ["SALES_PLAYBOOK_FILE"] = ""
os.environ["AI_PHONE_MAX_SENTENCES"] = "3"
os.environ["AI_PHONE_MAX_CHARS"] = "350"

from fastapi.testclient import TestClient  # noqa: E402

from app.auth.access import Tickets, require_access, require_editor  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def _signed_in(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Most tests are not about who may ask. Tests marked `access` get the real checks."""
    if request.node.get_closest_marker("access"):
        yield
        return
    app.dependency_overrides[require_access] = app.dependency_overrides[require_editor] = lambda: None
    monkeypatch.setattr(Tickets, "use", lambda self, ticket: True)
    yield
    app.dependency_overrides.pop(require_access, None)
    app.dependency_overrides.pop(require_editor, None)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
