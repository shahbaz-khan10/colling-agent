"""Who may use which endpoint, with the real checks (needs PostgreSQL)."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from pydantic import SecretStr

from app.auth.access import Tickets
from app.main import app
from tests.test_crm import Office, office  # noqa: F401  (fixture)

pytestmark = [pytest.mark.db, pytest.mark.access]

KEY = "k" * 32
# Everything else must refuse strangers. Add an endpoint here only on purpose.
OPEN = {
    ("get", "/health"), ("get", "/api/v1/health"), ("get", "/api/v1/system/info"), ("post", "/api/v1/auth/login"), ("post", "/api/v1/auth/logout"),
    ("get", "/api/v1/ai/health"), ("get", "/api/v1/stt/health"), ("get", "/api/v1/tts/health"), ("get", "/api/v1/realtime/health"),
    ("get", "/api/v1/knowledge/health"), ("get", "/api/v1/telephony/health"),
}
# Twilio signs its requests; without Twilio these do not exist.
SIGNED = re.compile(r"^/api/v1/calls/(inbound/webhook|\{call_id\}/webhook/\{kind\})$")


def set_key(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    runtime = app.state.telephony
    monkeypatch.setattr(runtime, "settings", runtime.settings.model_copy(update={"telephony_api_key": SecretStr(KEY)}))
    return {"X-API-Key": KEY}


def test_every_endpoint_refuses_strangers(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    set_key(monkeypatch)
    checked = 0
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if (method, path) in OPEN:
                continue
            url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"X-API-Key": "wrong"}):
                r = office.client.request(method, url, headers=headers, json={})
                expected = (401, 403, 404, 503) if SIGNED.match(path) else (401,)
                assert r.status_code in expected, (method, path, headers, r.status_code, r.text[:200])
                checked += 1
    assert checked > 150


def test_signed_in_users_and_the_key_have_access(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    headers = set_key(monkeypatch)
    for path in ("/api/v1/products", "/api/v1/knowledge/documents", "/api/v1/ai/conversations", "/api/v1/stt/models", "/api/v1/tts/voices"):
        office.rep.get(path)
        assert office.client.get(path, headers=headers).status_code == 200, path
    office.rep.ask("POST", "/api/v1/auth/logout", 204)
    office.rep.get("/api/v1/products", 401)


def test_only_admins_change_the_catalogue(office: Office, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    body: dict[str, Any] = {"name": f"Access test {uuid.uuid4().hex[:8]}", "price": "10", "currency": "USD"}
    refused = office.rep.post("/api/v1/products", body, 403)
    assert refused["error"]["code"] == "forbidden"
    product = office.admin.post("/api/v1/products", body)
    path = f"/api/v1/products/{product['id']}"
    office.rep.put(path, {"price": "1"}, 403)
    office.rep.ask("DELETE", path, 403)
    office.rep.post("/api/v1/products/import", {}, 403)
    office.rep.post("/api/v1/knowledge/reindex", {}, 403)
    office.rep.ask("DELETE", f"/api/v1/knowledge/documents/{uuid.uuid4()}", 403)
    assert office.rep.get(path)["price"] == "10.00"
    assert office.client.delete(path, headers=set_key(monkeypatch)).status_code == 204


def test_the_voice_socket_needs_a_fresh_ticket(office: Office) -> None:  # noqa: F811
    def start(ticket: str | None) -> dict[str, Any]:
        with office.client.websocket_connect("/api/v1/realtime/ws") as ws:
            ws.send_json({"type": "start", "ticket": ticket, "conversation_id": str(uuid.uuid4())})
            return ws.receive_json()  # type: ignore[no-any-return]

    assert start(None)["code"] == start("wrong")["code"] == "not_signed_in"
    ticket = office.rep.ask("POST", "/api/v1/realtime/ticket")["ticket"]
    assert start(ticket)["code"] != "not_signed_in"
    assert start(ticket)["code"] == "not_signed_in"  # works once


def test_tickets_expire() -> None:
    tickets = Tickets(valid_s=-1)
    assert not tickets.use(tickets.issue())
