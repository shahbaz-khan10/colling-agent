"""The Twilio adapter against a simulated Twilio: signed webhooks and the media
WebSocket go through the real API routes; Twilio's REST API is a mock."""

from __future__ import annotations

import base64
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.database.session import get_sessionmaker
from app.main import app
from app.models import Call, Conversation, Lead
from app.telephony.providers.twilio import TwilioProvider, signature
from tests.test_telephony_calls import NUMBER, Install, Phones, phones  # noqa: F401 - fixture

pytestmark = pytest.mark.db

TOKEN = "twilio-test-token"
SID = "CA" + "1" * 32


class Twilio:
    def __init__(self, p: Phones) -> None:
        self.p = p
        self.requests: list[tuple[str, dict[str, list[str]]]] = []
        self.fail_next = False
        self.provider = TwilioProvider(
            account_sid="AC1", auth_token=TOKEN, public_url="https://calls.example.com", webhook_prefix="/api/v1/calls",
            max_call_s=900, transport=httpx.MockTransport(self._rest),
        )
        p.service.provider = self.provider
        p.run(self.provider.start, p.service.on_event)

    def _rest(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"status": "active"})
        self.requests.append((request.url.path, parse_qs(request.content.decode())))
        if self.fail_next:
            self.fail_next = False
            return httpx.Response(400, json={"message": "Call is not in-progress", "code": 21220})
        return httpx.Response(201, json={"sid": SID})

    def post(self, path: str, *, sign: str | None = None, **params: str) -> httpx.Response:
        path = f"/api/v1/calls{path}"
        params = {"CallSid": SID, **params}
        given = sign if sign is not None else signature(TOKEN, f"https://calls.example.com{path}", params)
        return self.p.client.post(path, data=params, headers={"X-Twilio-Signature": given})

    def connect(self, ws: Any, twiml: str) -> None:
        values = dict(re.findall(r'<Parameter name="(\w+)" value="([^"]+)"', twiml))
        ws.send_json({"event": "connected"})
        ws.send_json({"event": "start", "streamSid": "MZ1", "start": {"callSid": SID, "customParameters": values}})

    def media(self) -> Any:
        return self.p.client.websocket_connect("/api/v1/calls/media")


def play_until(ws: Any, mark: str) -> int:
    """Act like Twilio: take the audio and confirm every mark. Returns the bytes of audio."""
    total = 0
    while True:
        message = ws.receive_json()
        if message["event"] == "media":
            total += len(base64.b64decode(message["media"]["payload"]))
        elif message["event"] == "mark":
            ws.send_json({"event": "mark", "mark": message["mark"]})
            if message["mark"]["name"] == mark:
                return total


@pytest.fixture
def twilio(phones: Install) -> Iterator[Twilio]:  # noqa: F811
    started = datetime.now(UTC)
    yield Twilio(phones())
    with get_sessionmaker()() as session:
        mine = (Call.created_at >= started, Call.provider == "twilio", Call.phone_number == NUMBER)
        talks = [c for c in session.scalars(select(Call.conversation_id).where(*mine)) if c]
        numbers = select(Call.phone_number).where(*mine)
        session.execute(delete(Lead).where(Lead.created_at >= started, Lead.phone_number.in_(numbers)))
        session.execute(delete(Call).where(*mine))
        session.execute(delete(Conversation).where(Conversation.id.in_(talks)))
        session.commit()


def test_signature_matches_twilios_published_example() -> None:
    params = {
        "CallSid": "CA1234567890ABCDE",
        "Caller": "+14158675310",
        "Digits": "1234",
        "From": "+14158675310",
        "To": "+18005551212",
    }
    url = "https://example.com/myapp.php?foo=1&bar=2"
    assert signature("12345", url, params) == "L/OH5YylLD5NRKLltdqwSvS0BnU="


def test_webhooks_without_a_valid_signature_are_refused(twilio: Twilio) -> None:
    for path in ("/inbound/webhook", f"/{uuid.uuid4()}/webhook/status"):
        assert twilio.post(path, sign="", From=NUMBER).status_code == 403
        assert twilio.post(path, sign="bm90IHJpZ2h0", From=NUMBER).status_code == 403
    params = {"CallSid": SID, "From": NUMBER}
    good = signature(TOKEN, "https://calls.example.com/api/v1/calls/inbound/webhook", params)
    assert twilio.post("/inbound/webhook", sign=good, From="+923009999999").status_code == 403  # changed on the way
    assert twilio.p.service.calls == {}


def test_webhooks_do_not_exist_for_other_providers(phones: Install) -> None:  # noqa: F811
    assert phones().client.post("/api/v1/calls/inbound/webhook", data={}).status_code == 404


def test_outbound_call_with_audio_in_both_directions(twilio: Twilio) -> None:
    p = twilio.p
    call_id = p.dialed()
    path, sent = twilio.requests[0]
    assert path.endswith("/Accounts/AC1/Calls.json") and sent["To"] == [NUMBER]
    assert sent["Url"] == [f"https://calls.example.com/api/v1/calls/{call_id}/webhook/answered"]
    twilio.post(f"/{call_id}/webhook/status", CallStatus="ringing")
    assert p.get(call_id)["status"] == "ringing"
    twiml = twilio.post(f"/{call_id}/webhook/answered", CallStatus="in-progress").text
    assert 'url="wss://calls.example.com/api/v1/calls/media"' in twiml
    with twilio.media() as ws:
        twilio.connect(ws, twiml)
        assert play_until(ws, "e1") > 1600  # at least 0.2 s of 8 kHz mu-law speech
        p.until(call_id, status="in_progress")
        ws.send_json({"event": "stop"})
        twilio.post(f"/{call_id}/webhook/status", CallStatus="completed")
        assert p.until(call_id, status="completed")["result"] == "customer_hung_up"


@pytest.mark.parametrize(
    ("status", "sip", "expected"),
    [("busy", "486", "busy"), ("no-answer", "480", "no_answer"), ("no-answer", "603", "rejected"), ("failed", "404", "failed")],
)
def test_unanswered(twilio: Twilio, status: str, sip: str, expected: str) -> None:
    call_id = twilio.p.dialed()
    twilio.post(f"/{call_id}/webhook/status", CallStatus=status, SipResponseCode=sip)
    assert twilio.p.until(call_id, status=expected)["failure_reason"] == f"SIP {sip}"


def test_inbound_call(twilio: Twilio) -> None:
    r = twilio.post("/inbound/webhook", From=NUMBER, To="+14155550100")
    assert r.headers["content-type"].startswith("application/xml") and "<Stream" in r.text
    again = twilio.post("/inbound/webhook", From=NUMBER, To="+14155550100")  # Twilio retries
    assert again.text == r.text and len(twilio.p.service.calls) == 1
    call_id = str(next(iter(twilio.p.service.calls)))
    with twilio.media() as ws:
        twilio.connect(ws, r.text)
        assert play_until(ws, "e1") > 0
        twilio.post(f"/{call_id}/webhook/status", CallStatus="completed")
        assert twilio.p.until(call_id, status="completed")["direction"] == "inbound"


def test_media_connection_needs_our_token(twilio: Twilio) -> None:
    call_id = twilio.p.dialed()
    twiml = twilio.post(f"/{call_id}/webhook/answered").text
    forged = re.sub(r'(name="token" value=")[^"]+', r"\g<1>0000", twiml)
    with twilio.media() as ws:
        twilio.connect(ws, forged)
        assert ws.receive()["type"] == "websocket.close"


def test_transfer_keeps_the_call_and_returns_to_the_ai_when_nobody_answers(twilio: Twilio) -> None:
    p = twilio.p
    call_id = p.dialed()
    twiml = twilio.post(f"/{call_id}/webhook/answered").text
    with twilio.media() as ws:
        twilio.connect(ws, twiml)
        play_until(ws, "e2")  # the whole greeting
        p.until(call_id, status="in_progress")
        # Twilio refuses the first attempt: the AI goes on over the SAME stream,
        # because closing it would have ended the customer's call.
        twilio.fail_next = True
        p.post(call_id, "transfer")
        call = p.until(call_id, handoff_status="failed", status="in_progress")
        assert "Call is not in-progress" in call["handoff_reason"]
        assert play_until(ws, "e1") > 0  # "none of my colleagues could answer"
        p.post(call_id, "transfer")
        assert "<Number" in twilio.requests[-1][1]["Twiml"][0] and "+92" not in p.get(call_id)["handoff_target"]
        assert p.get(call_id)["handoff_status"] == "requested"
    again = twilio.post(f"/{call_id}/webhook/transfer-result", DialCallStatus="no-answer").text
    with twilio.media() as ws:
        twilio.connect(ws, again)
        assert play_until(ws, "e1") > 0
        call = p.get(call_id)
        assert (call["status"], call["handoff_status"], call["handoff_reason"]) == ("in_progress", "failed", "no-answer")
        p.post(call_id, "transfer")
    twilio.post(f"/{call_id}/webhook/transfer-status", CallStatus="in-progress")
    call = p.get(call_id)
    assert (call["status"], call["handoff_status"]) == ("transferred", "completed")
    twilio.post(f"/{call_id}/webhook/status", CallStatus="completed")
    assert p.until(call_id, status="completed")["result"] == "transferred"


def test_auth_token_never_reaches_twilio_markup_or_health(twilio: Twilio) -> None:
    call_id = twilio.p.dialed()
    assert TOKEN not in twilio.post(f"/{call_id}/webhook/answered").text
    assert TOKEN not in twilio.p.client.get("/api/v1/telephony/health").text
    assert app.state.telephony.settings.telephony_api_key.get_secret_value() not in str(app.state.telephony.settings)
