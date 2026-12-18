"""Who may use the model, catalogue and voice endpoints (Phase 11).

Signed-in users, and programs that know the API key of the call endpoints. Only an owner
or admin may change the catalogue: the AI quotes its prices to customers."""

from __future__ import annotations

import hmac
import secrets
import time

from fastapi import Depends
from starlette.requests import HTTPConnection

from app.auth.deps import bearer_token
from app.auth.service import ForbiddenError, UnauthenticatedError, user_for
from app.database.session import get_sessionmaker
from app.models import UserRole


def _has_key(conn: HTTPConnection) -> bool:
    given = conn.headers.get("x-api-key")
    if not given:
        return False
    expected = conn.app.state.telephony.settings.telephony_api_key
    if expected is None or not hmac.compare_digest(given.encode(), expected.get_secret_value().encode()):
        raise UnauthenticatedError("The X-API-Key header is not valid.")
    return True


def _role(conn: HTTPConnection) -> UserRole | None:
    """None: a program with the key. The database connection is given back at once,
    not held while a model answers."""
    if _has_key(conn):
        return None
    token = bearer_token(conn.headers.get("authorization"))
    with get_sessionmaker()() as db:
        return user_for(db, token).role


def require_access(conn: HTTPConnection) -> None:
    # Health checks are for monitoring; the voice WebSocket checks its own ticket.
    if conn.scope["type"] == "http" and not conn.url.path.endswith("/health"):
        _role(conn)


def require_editor(conn: HTTPConnection) -> None:
    if _role(conn) is UserRole.MEMBER:
        raise ForbiddenError("Only an admin or owner can change the catalogue.")


Access = Depends(require_access)
Editor = Depends(require_editor)


class Tickets:
    """Lets a signed-in page open one voice WebSocket: browsers cannot send a header there."""

    def __init__(self, valid_s: float = 60) -> None:
        self._valid_s = valid_s
        self._until: dict[str, float] = {}

    def issue(self) -> str:
        now = time.monotonic()
        self._until = {t: until for t, until in self._until.items() if until > now}
        ticket = secrets.token_urlsafe(24)
        self._until[ticket] = now + self._valid_s
        return ticket

    def use(self, ticket: str | None) -> bool:
        return bool(ticket) and self._until.pop(ticket or "", 0) > time.monotonic()


__all__ = ["Access", "Editor", "Tickets", "require_access", "require_editor"]
