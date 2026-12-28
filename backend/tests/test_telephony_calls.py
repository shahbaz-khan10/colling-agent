"""Phone calls from the API to the database, with a simulated telephone system
and fake models. `scripts/telephony_live_test.py` does the same over real SIP."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, select

from app.ai.runtime import build_runtime
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.main import app
from app.models import Call, CallDirection, CallStatus, Conversation, Customer, DoNotCall, Lead
from app.realtime.events import MemoryEventSink
from app.realtime.runtime import build_realtime_runtime
from app.stt.runtime import build_stt_runtime
from app.telephony.providers.base import (
    CallAnswered,
    CallEnded,
    CallIncoming,
    CallRinging,
    Capabilities,
    Outcome,
    TelephonyError,
    TelephonyUnavailableError,
    TransferAnswered,
    TransferFailed,
)
from app.telephony.runtime import build_telephony_runtime
from app.telephony.service import _TRANSFER_FAILED_LINE
from app.telephony.store import DuplicateCallError
from app.tts.runtime import build_tts_runtime
from tests.fakes import FAKE_MODEL, FakeProvider
from tests.realtime_fakes import EnergyDetector, silence, speech
from tests.stt_fakes import FakeSTTProvider
from tests.telephony_fakes import FakeMedia, FakeTelephony
from tests.test_realtime_api import FAST
from tests.tts_fakes import FakeTTSProvider

pytestmark = pytest.mark.db

KEY = "test-telephony-key-0123456789"
NUMBER = "+923001234599"
HEADERS = {"X-API-Key": KEY}
CONSENT = {"confirmed": True, "source": "web form"}


class Phones:
    """Drives the fake telephone system from a test."""

    def __init__(self, client: TestClient, provider: FakeTelephony, service: Any) -> None:
        self.client, self.provider, self.service = client, provider, service

    def run(self, fn: Callable[..., Any], *args: Any) -> Any:
        return self.client.portal.call(fn, *args)  # type: ignore[union-attr]

    def emit(self, event: Any) -> None:
        self.run(self.provider.emit, event)

    def dial(self, number: str = NUMBER, *, headers: dict[str, str] | None = None, **extra: Any) -> Any:
        body = {"phone_number": number, "authorized_by": "Test Manager", "consent": CONSENT, **extra}
        return self.client.post("/api/v1/calls/outbound", json=body, headers={**HEADERS, **(headers or {})})

    def post(self, call_id: str, action: str, **json: Any) -> Any:
        return self.client.post(f"/api/v1/calls/{call_id}/{action}", json=json or None, headers=HEADERS)

    def get(self, call_id: Any) -> dict[str, Any]:
        return self.client.get(f"/api/v1/calls/{call_id}", headers=HEADERS).json()  # type: ignore[no-any-return]

    def wait(self, check: Callable[[], Any], what: str = "condition", timeout: float = 8) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if value := check():
                return value
            time.sleep(0.02)
        raise AssertionError(f"timed out waiting for {what}")

    def until(self, call_id: Any, **want: Any) -> dict[str, Any]:
        def check() -> dict[str, Any] | None:
            call = self.get(call_id)
            return call if all(call[k] == v for k, v in want.items()) else None

        try:
            return self.wait(check)  # type: ignore[no-any-return]
        except AssertionError:
            raise AssertionError(f"wanted {want}, got {self.get(call_id)}") from None

    def media(self, call_id: str, index: int = 0) -> FakeMedia:
        streams = self.provider.media.setdefault(uuid.UUID(call_id), [])
        self.wait(lambda: len(streams) > index, "audio")
        return streams[index]

    def spoken(self, media: FakeMedia, count: int) -> None:
        self.wait(lambda: len(media.played) >= count, f"{count} spoken sentences")

    def listening(self, call_id: str) -> None:
        def check() -> bool:
            call = self.service.calls.get(uuid.UUID(call_id))
            return bool(call and call.session and call.session.voice.state.value == "listening")

        self.wait(check, "the AI to listen")

    def says(self, media: FakeMedia) -> None:
        self.run(media.hear, speech(600) + silence(600))

    def dialed(self, **extra: Any) -> str:
        call_id: str = self.dial(**extra).json()["id"]
        self.until(call_id, status="dialing")
        return call_id

    def answered(self, **extra: Any) -> tuple[str, FakeMedia]:
        """An outbound call that the customer answered, after the greeting: the two-sentence greeting, or
        for a lead whose name we know the one-sentence "Hello, am I speaking with ...?"."""
        call_id = self.dialed(**extra)
        self.emit(CallAnswered(uuid.UUID(call_id)))
        media = self.media(call_id)
        call = self.service.calls.get(uuid.UUID(call_id))
        named = call is not None and call.profile is not None and call.profile.name is not None
        self.spoken(media, 1 if named else 2)
        self.listening(call_id)
        return call_id, media

    def ring(self, number: str = "03001234599") -> str:
        """The customer calls us."""
        call_id = uuid.uuid4()
        self.emit(CallIncoming(call_id, number, "+922112345678", f"in-{call_id}"))
        return str(call_id)


Install = Callable[..., Phones]


@pytest.fixture
def phones() -> Iterator[Install]:
    started = datetime.now(UTC)
    with TestClient(app) as client:
        names = ("ai", "stt", "tts", "realtime", "telephony")
        saved = {n: getattr(app.state, n) for n in names}
        services: list[Any] = []

        def install(
            *,
            said: str = "Do you sell headphones?",
            reply: str = "Yes, we do.",
            capabilities: Capabilities | None = None,
            tts: FakeTTSProvider | None = None,
            now: datetime | None = None,
            **overrides: Any,
        ) -> Phones:
            settings = get_settings().model_copy(
                update={
                    "ollama_model": FAKE_MODEL,
                    **FAST,
                    "conv_max_sessions": 2,
                    "ai_company_name": "Example Store",
                    "telephony_api_key": SecretStr(KEY),
                    "telephony_caller_id": "+922112345678",
                    "telephony_outbound_hours": "",
                    "telephony_handoff_targets": "7002,7003",
                    "telephony_test_extensions": "7091",
                    "telephony_calls_per_minute": 600,
                    "telephony_max_attempts_per_day": 100,
                    "telephony_filler_after_ms": 0,
                    **overrides,
                }
            )
            app.state.ai = build_runtime(settings, provider=FakeProvider([reply]), knowledge=None)
            app.state.stt = build_stt_runtime(settings, provider=FakeSTTProvider(said))
            app.state.tts = build_tts_runtime(settings, provider=tts or FakeTTSProvider(seconds_per_chunk=0.2))
            app.state.realtime = build_realtime_runtime(
                settings, detector_factory=EnergyDetector, events=MemoryEventSink()
            )
            provider = FakeTelephony(capabilities=capabilities)
            app.state.telephony = build_telephony_runtime(app, settings, provider=provider)
            service: Any = app.state.telephony.service
            service._end_grace_s = 0.3
            if now is not None:
                service._now = lambda: now
            client.portal.call(service.start)  # type: ignore[union-attr]
            services.append(service)
            return Phones(client, provider, service)

        try:
            yield install
        finally:
            for service in services:
                client.portal.call(service.stop)  # type: ignore[union-attr]
            for name, value in saved.items():
                setattr(app.state, name, value)
    with get_sessionmaker()() as session:
        mine = (Call.created_at >= started, Call.provider == "fake")
        talks = [c for c in session.scalars(select(Call.conversation_id).where(*mine)) if c]
        session.execute(delete(DoNotCall).where(DoNotCall.phone_number == NUMBER))
        numbers = select(Call.phone_number).where(*mine)
        session.execute(delete(Lead).where(Lead.created_at >= started, Lead.phone_number.in_(numbers)))
        session.execute(delete(Customer).where(Customer.created_at >= started, Customer.phone_number.in_(numbers)))
        session.execute(delete(Call).where(*mine))
        session.execute(delete(Conversation).where(Conversation.id.in_(talks)))
        session.commit()


# --- outbound: initiation and permission ------------------------------------------------------


def test_outbound_call_is_dialled_and_stored(phones: Install) -> None:
    p = phones()
    lead = str(uuid.uuid4())
    r = p.dial("0300 1234599", lead_id=lead, purpose="Follow up on your order")
    assert r.status_code == 202
    call = p.until(r.json()["id"], status="dialing")
    assert p.provider.dialed == [(NUMBER, "+922112345678")]
    assert call["direction"] == "outbound" and call["phone_number"] == NUMBER and call["lead_id"] == lead
    assert call["authorized_by"] == "Test Manager" and call["consent"]["source"] == "web form"
    p.emit(CallRinging(uuid.UUID(call["id"])))
    assert p.get(call["id"])["status"] == "ringing"


@pytest.mark.parametrize(
    "change", [{"consent": {**CONSENT, "confirmed": False}}, {"consent": None}, {"authorized_by": ""}]
)
def test_call_without_consent_or_authorisation_is_refused(phones: Install, change: dict[str, Any]) -> None:
    p = phones()
    assert p.dial(**change).status_code == 422
    assert p.provider.dialed == []


@pytest.mark.parametrize(
    ("number", "status", "code"),
    [
        ("12", 422, "invalid_phone_number"),
        ("+92300", 422, "invalid_phone_number"),
        ("7002", 422, "invalid_phone_number"),  # an extension that is not listed
        ("+14155552671", 403, "number_not_allowed"),  # a country that is not enabled
    ],
)
def test_invalid_and_forbidden_numbers(phones: Install, number: str, status: int, code: str) -> None:
    r = phones().dial(number)
    assert (r.status_code, r.json()["error"]["code"]) == (status, code)


def test_api_key_is_required_everywhere(phones: Install) -> None:
    p = phones()
    call = f"/calls/{uuid.uuid4()}"
    for method, path in [
        ("POST", "/calls/outbound"),
        ("GET", "/calls"),
        ("GET", call),
        ("POST", f"{call}/hangup"),
        ("POST", f"{call}/transfer"),
        ("POST", f"{call}/hold"),
        ("POST", f"{call}/resume"),
        ("GET", f"{call}/recording"),
        ("DELETE", f"{call}/recording"),
        ("GET", "/telephony/do-not-call"),
        ("POST", "/telephony/do-not-call"),
        ("DELETE", "/telephony/do-not-call/1"),
    ]:
        for headers in ({}, {"X-API-Key": "wrong"}):
            assert p.client.request(method, f"/api/v1{path}", headers=headers).status_code == 401, (method, path)


def test_duplicate_calls_are_prevented(phones: Install) -> None:
    p = phones()
    first = p.dial(headers={"Idempotency-Key": "test-order-1"})
    again = p.dial(headers={"Idempotency-Key": "test-order-1"})
    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json()["id"] == again.json()["id"]
    other = p.dial()
    assert (other.status_code, other.json()["error"]["code"]) == (409, "duplicate_call")
    p.until(first.json()["id"], status="dialing")
    assert len(p.provider.dialed) == 1


def test_database_itself_refuses_a_second_active_call(phones: Install) -> None:
    p = phones()
    p.dialed()

    async def insert() -> None:
        await p.service.store.create(
            provider="fake", direction=CallDirection.OUTBOUND, phone_number=NUMBER, status=CallStatus.QUEUED
        )

    with pytest.raises(DuplicateCallError):
        p.run(insert)


def test_do_not_call_list(phones: Install) -> None:
    p = phones()
    r = p.client.post("/api/v1/telephony/do-not-call", json={"phone_number": "03001234599"}, headers=HEADERS)
    assert r.status_code == 201 and r.json()["phone_number"] == NUMBER
    assert p.dial().json()["error"]["message"] == "This number is on the do-not-call list."
    assert p.client.delete(f"/api/v1/telephony/do-not-call/{NUMBER}", headers=HEADERS).status_code == 204
    assert p.dial().status_code == 202


def test_outbound_hours_and_company_name(phones: Install) -> None:
    night = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)  # 03:00 in Karachi
    p = phones(telephony_outbound_hours="Mon-Sat 09:00-20:00", now=night)
    assert "permitted calling hours" in p.dial().json()["error"]["message"]
    assert phones(ai_company_name="").dial().status_code == 403


def test_attempts_per_day(phones: Install) -> None:
    p = phones(telephony_max_attempts_per_day=1)
    call_id = p.dialed()
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.NO_ANSWER))
    p.until(call_id, status="no_answer")
    assert p.dial().status_code == 429


def test_rate_limit(phones: Install) -> None:
    p = phones(telephony_calls_per_minute=1)
    call_id = p.dialed()
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.BUSY))
    p.until(call_id, status="busy")
    r = p.dial("7091")
    assert r.status_code == 429 and "last minute" in r.json()["error"]["message"]


def test_capacity(phones: Install) -> None:
    p = phones(conv_max_sessions=1)
    p.dialed()
    r = p.dial("7091")
    assert r.status_code == 429 and "busy" in r.json()["error"]["message"]


def test_no_call_when_the_voice_engine_is_not_ready(phones: Install) -> None:
    p = phones(tts=FakeTTSProvider(available=False))
    r = p.dial()
    assert r.status_code == 503 and "tts" in r.json()["error"]["message"]
    assert p.client.get("/api/v1/telephony/health").status_code == 503


# --- results of a call --------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", [Outcome.BUSY, Outcome.REJECTED, Outcome.NO_ANSWER, Outcome.FAILED])
def test_unanswered_calls(phones: Install, outcome: Outcome) -> None:
    p = phones()
    call_id = p.dialed()
    p.emit(CallEnded(uuid.UUID(call_id), outcome, "SIP 4xx"))
    call = p.until(call_id, status=outcome.value)
    assert call["ended_at"] and call["duration_s"] == 0 and call["answered_at"] is None
    assert call["result"] == outcome.value and call["failure_reason"] == "SIP 4xx"
    assert p.dial().status_code == 202  # the number is free again


def test_provider_refusing_to_dial_is_a_failed_call(phones: Install) -> None:
    p = phones()
    p.provider.dial_error = TelephonyUnavailableError("Asterisk is not reachable.")
    call = p.until(p.dial().json()["id"], status="failed")
    assert call["failure_reason"] == "Asterisk is not reachable."


def test_cancel_before_anyone_answers(phones: Install) -> None:
    p = phones()
    call_id = p.dialed()
    assert p.post(call_id, "hangup").status_code == 202
    assert ("hangup", uuid.UUID(call_id)) in p.provider.log
    p.wait(lambda: not p.service.calls, "the end")
    assert p.post(call_id, "hangup").status_code == 409
    assert p.post(str(uuid.uuid4()), "hangup").status_code == 404


# --- the conversation on the line -----------------------------------------------------------------


def test_answered_call_talks_to_the_existing_engine(phones: Install) -> None:
    p = phones()
    call_id, media = p.answered()
    call = p.get(call_id)
    assert call["status"] == "in_progress" and call["answered_at"] and call["conversation_id"]
    spoken = " ".join(text for text, _ in app.state.tts.service.provider.calls)
    assert "this is an AI assistant calling from Example Store" in spoken  # what it is, and for whom
    p.says(media)
    p.spoken(media, 3)  # the answer is spoken on the line
    p.listening(call_id)
    call = p.get(call_id)
    assert [(t["role"], t["text"]) for t in call["transcript"]] == [
        ("customer", "Do you sell headphones?"),
        ("agent", "Yes, we do."),
    ]
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    call = p.until(call_id, status="completed")
    assert call["result"] == "customer_hung_up" and call["duration_s"] > 0
    p.wait(lambda: not app.state.realtime.sessions and not p.service.calls, "clean-up")


def test_silent_line_still_ends_the_customers_turn(phones: Install) -> None:
    """Phones with silence suppression send nothing between words."""
    p = phones()
    _, media = p.answered()
    p.run(media.hear, speech(600))  # and then no packets at all
    p.spoken(media, 3)


def test_the_greeting_cannot_be_interrupted(phones: Install) -> None:
    p = phones()
    p.provider.auto_play = False
    call_id = p.dialed()
    p.emit(CallAnswered(uuid.UUID(call_id)))
    media = p.media(call_id)
    p.spoken(media, 1)
    p.says(media)
    time.sleep(0.3)
    assert media.cleared == 0


def test_customer_interrupts_the_ai(phones: Install) -> None:
    p = phones(reply="We have three models. They all come in black. Which one would you like?")
    _, media = p.answered()
    media.auto_play = False  # the AI keeps talking
    p.says(media)
    p.spoken(media, 3)
    before = len(media.played)
    p.says(media)
    p.wait(lambda: media.cleared == 1, "playback to stop")
    p.spoken(media, before + 1)  # the new question gets its own answer
    assert "ai_interrupted" in [e.event_type for e in app.state.realtime.events.events]


def test_filler_covers_a_slow_answer(phones: Install) -> None:
    p = phones(telephony_filler_after_ms=50, tts=FakeTTSProvider(seconds_per_chunk=0.2, delay_s=0.2))
    filler = p.service.settings.telephony_filler_text
    p.wait(lambda: any(filler in cache for cache in p.service._phrases.values()), "prepared phrases", 20)
    _, media = p.answered()
    p.says(media)
    p.spoken(media, 4)
    assert media.played[2][0] == "filler"


def test_call_context_reaches_the_model(phones: Install) -> None:
    p = phones()
    _, media = p.answered(purpose="Your order is ready")
    p.says(media)
    p.spoken(media, 3)
    prompt = "\n".join(m.content for m in app.state.ai.conversations.llm.provider.requests[-1])
    assert "Reason for the call: Your order is ready" in prompt and "You called the customer" in prompt


def test_audio_that_cannot_be_connected_ends_the_call(phones: Install) -> None:
    p = phones()
    p.provider.media_error = TelephonyError("no audio")
    call_id = p.dialed()
    p.emit(CallAnswered(uuid.UUID(call_id)))
    assert p.until(call_id, status="completed")["result"] == "audio_failed"


def test_provider_disconnects_during_a_call(phones: Install) -> None:
    p = phones()
    call_id, _ = p.answered()
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED, "provider_disconnected"))
    call = p.until(call_id, status="completed")
    assert call["result"] == "provider_disconnected" and call["answered_at"] and call["ended_at"]


def test_lost_audio_without_any_report_closes_the_call(phones: Install) -> None:
    p = phones()
    p.provider.silent_hangup = True
    call_id, media = p.answered()
    p.run(media.close)
    assert p.until(call_id, status="completed")["ended_at"]


def test_call_time_limit(phones: Install) -> None:
    p = phones(telephony_max_call_minutes=0.03)
    call_id, _ = p.answered()
    assert p.until(call_id, status="completed")["result"] == "max_duration"


def test_calls_left_open_by_a_crash_are_closed(phones: Install) -> None:
    p = phones()

    async def leftover() -> uuid.UUID:
        row = await p.service.store.create(
            provider="fake", direction=CallDirection.OUTBOUND, phone_number=NUMBER, status=CallStatus.IN_PROGRESS
        )
        await p.service.store.close_abandoned("fake")
        return row.id  # type: ignore[no-any-return]

    call = p.get(p.run(leftover))
    assert call["status"] == "failed" and call["ended_at"]


# --- inbound ---------------------------------------------------------------------------------------


def test_inbound_call_is_answered_and_greeted(phones: Install) -> None:
    p = phones()
    call_id = p.ring()
    assert ("answer", uuid.UUID(call_id)) in p.provider.log
    media = p.media(call_id)
    p.spoken(media, 1)
    p.listening(call_id)
    before = len(media.played)
    p.says(media)
    p.spoken(media, before + 1)
    call = p.get(call_id)
    assert (call["direction"], call["status"], call["phone_number"]) == ("inbound", "in_progress", NUMBER)


def test_inbound_outside_business_hours(phones: Install) -> None:
    sunday = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    p = phones(telephony_business_hours="Mon-Fri 09:00-18:00", now=sunday)
    call = p.until(p.ring(), status="completed")
    assert call["result"] == "after_hours" and call["transcript"] == []


def test_inbound_is_refused_when_busy(phones: Install) -> None:
    p = phones(conv_max_sessions=1)
    p.dialed(number="7091")
    call_id = p.ring()
    assert ("reject", uuid.UUID(call_id)) in p.provider.log
    assert p.until(call_id, status="failed")["result"] == "not_accepted"


# --- hand-off, hold -----------------------------------------------------------------------------------


def test_customer_asks_for_a_person(phones: Install) -> None:
    p = phones(said="Can I talk to a real person please?")
    call_id, media = p.answered()
    cid = uuid.UUID(call_id)
    p.says(media)
    p.wait(lambda: ("transfer", cid, "7002") in p.provider.log, "the transfer")
    call = p.get(call_id)
    # Requested is not completed: nobody has answered yet.
    assert (call["status"], call["handoff_status"]) == ("transferring", "requested")
    assert p.service.calls[cid].session is None  # the AI has stopped
    p.emit(TransferAnswered(cid))
    call = p.get(call_id)
    assert (call["status"], call["handoff_status"], call["handoff_target"]) == ("transferred", "completed", "7002")
    assert call["transcript"][0]["text"] == "Can I talk to a real person please?"  # kept for the colleague
    p.emit(CallEnded(cid, Outcome.COMPLETED))
    assert p.until(call_id, status="completed")["result"] == "transferred"


def test_failed_transfer_returns_to_the_ai(phones: Install) -> None:
    p = phones()
    call_id, _ = p.answered()
    assert p.post(call_id, "transfer", target="7003").status_code == 202
    conversation = p.get(call_id)["conversation_id"]
    p.emit(TransferFailed(uuid.UUID(call_id), "no_answer (SIP 480)"))
    media = p.media(call_id, 1)
    p.spoken(media, 1)  # "none of my colleagues could answer"
    p.listening(call_id)
    call = p.get(call_id)
    assert (call["status"], call["handoff_status"]) == ("in_progress", "failed")
    assert call["handoff_reason"] == "no_answer (SIP 480)"
    before = len(media.played)
    p.says(media)
    p.spoken(media, before + 1)
    assert p.get(call_id)["conversation_id"] == conversation  # nothing was forgotten


def test_transfer_that_cannot_start_is_reported_as_failed(phones: Install) -> None:
    p = phones(said="Transfer me to an agent.")
    p.provider.transfer_error = TelephonyError("trunk down")
    call_id, media = p.answered()
    p.says(media)
    assert p.until(call_id, handoff_status="failed", status="in_progress")["handoff_reason"] == "trunk down"


def test_customer_hangs_up_while_the_colleague_rings(phones: Install) -> None:
    p = phones()
    call_id, _ = p.answered()
    p.post(call_id, "transfer")
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    call = p.until(call_id, status="completed")
    assert call["handoff_status"] == "failed" and call["result"] == "customer_hung_up"


def test_only_configured_targets_can_be_reached(phones: Install) -> None:
    p = phones()
    call_id, _ = p.answered()
    assert p.post(call_id, "transfer", target="+923009999999").status_code == 403
    assert p.get(call_id)["status"] == "in_progress"


def test_no_colleague_configured_is_said_honestly(phones: Install) -> None:
    p = phones(said="I want to speak to a manager.", telephony_handoff_targets="")
    call_id, media = p.answered()
    p.says(media)
    call = p.until(call_id, handoff_status="failed")
    assert call["status"] == "in_progress"
    p.wait(lambda: len(p.get(call_id)["transcript"]) == 2, "the reply")
    assert "can't" in p.get(call_id)["transcript"][1]["text"]


# --- hand-off: the AI never promises a transfer it cannot make (T01) -----------------------------


def test_offline_colleague_is_never_promised(phones: Install) -> None:
    """7002 not logged in: the AI says so honestly, offers a call back, and does not ring anyone."""
    p = phones(said="Can I talk to a real person please?", telephony_handoff_targets="7002")
    p.provider.reachable["7002"] = False
    call_id, media = p.answered()
    p.says(media)
    call = p.until(call_id, handoff_status="failed")
    assert call["status"] == "in_progress"  # still talking to the AI
    assert "no colleague's phone was reachable" in call["handoff_reason"]
    p.wait(lambda: len(p.get(call_id)["transcript"]) == 2, "the reply")
    said = p.get(call_id)["transcript"][1]["text"]
    assert "call you back" in said and "connect you" not in said.lower()
    assert not [e for e in p.provider.log if e[0] == "transfer"]  # nobody was rung


def test_reachable_colleague_is_rung_and_success_waits_for_their_answer(phones: Install) -> None:
    p = phones(said="Can I talk to a real person please?", telephony_handoff_targets="7002")
    p.provider.reachable["7002"] = True
    call_id, media = p.answered()
    cid = uuid.UUID(call_id)
    p.says(media)
    p.wait(lambda: ("transfer", cid, "7002") in p.provider.log, "the transfer")
    said = p.get(call_id)["transcript"][1]["text"]
    assert "let me see if a colleague is free" in said.lower()  # no claim that it worked
    assert p.get(call_id)["handoff_status"] == "requested"
    p.emit(TransferAnswered(cid))
    assert p.until(call_id, status="transferred")["handoff_status"] == "completed"


def test_the_first_reachable_colleague_is_rung(phones: Install) -> None:
    p = phones(said="Transfer me to an agent.")  # targets 7002, 7003
    p.provider.reachable.update({"7002": False, "7003": True})
    call_id, media = p.answered()
    p.says(media)
    p.wait(lambda: ("transfer", uuid.UUID(call_id), "7003") in p.provider.log, "the transfer to 7003")


def test_colleague_not_answering_in_time_offers_a_call_back(phones: Install) -> None:
    """Asterisk gives up after TELEPHONY_HANDOFF_TIMEOUT_S: back to the AI, with an honest reply."""
    p = phones()
    call_id, _ = p.answered()
    assert p.post(call_id, "transfer").status_code == 202
    p.emit(TransferFailed(uuid.UUID(call_id), "no_answer (timeout)"))
    call = p.until(call_id, status="in_progress", handoff_status="failed")
    assert call["handoff_reason"] == "no_answer (timeout)"
    p.spoken(p.media(call_id, 1), 1)
    assert "call you back" in _TRANSFER_FAILED_LINE  # what the customer just heard


def test_failed_availability_check_still_tries_and_reports_honestly(phones: Install) -> None:
    """If the phone system cannot say, the transfer is tried; its failure is reported, not hidden."""
    p = phones(said="Transfer me to an agent.", telephony_handoff_targets="7002")
    p.provider.transfer_error = TelephonyError("Asterisk refused the request: Allocation failed")
    call_id, media = p.answered()
    p.says(media)
    call = p.until(call_id, handoff_status="failed", status="in_progress")
    assert call["handoff_reason"] == "Asterisk refused the request: Allocation failed"


def test_hold_and_resume(phones: Install) -> None:
    p = phones()
    call_id, _ = p.answered()
    assert p.post(call_id, "hold").json()["status"] == "on_hold"
    assert p.post(call_id, "hold").status_code == 409
    assert p.post(call_id, "resume").json()["status"] == "in_progress"
    p.spoken(p.media(call_id, 1), 1)


def test_unsupported_features_say_so(phones: Install) -> None:
    p = phones(capabilities=Capabilities())
    call_id, _ = p.answered()
    for action in ("hold", "transfer"):
        r = p.post(call_id, action)
        assert (r.status_code, r.json()["error"]["code"]) == (501, "not_supported_by_provider")


# --- compliance ------------------------------------------------------------------------------------------


def test_stop_calling_me_is_obeyed(phones: Install) -> None:
    p = phones(said="Please don't call me again.")
    call_id, media = p.answered()
    p.says(media)
    assert p.until(call_id, status="completed")["result"] == "opted_out"
    assert p.dial().json()["error"]["message"] == "This number is on the do-not-call list."


def test_recording_needs_the_customers_consent(phones: Install) -> None:
    p = phones(telephony_recording_enabled=True)
    call_id, _ = p.answered()
    assert p.get(call_id)["recorded"] is False and p.provider.recordings == {}


def test_recording_is_off_by_default(phones: Install) -> None:
    p = phones()
    p.answered(consent={**CONSENT, "recording": True})
    assert p.provider.recordings == {}


def test_recording_access_and_deletion(phones: Install) -> None:
    p = phones(telephony_recording_enabled=True)
    call_id = p.dialed(consent={**CONSENT, "recording": True})
    url = f"/api/v1/calls/{call_id}/recording"
    p.emit(CallAnswered(uuid.UUID(call_id)))
    p.spoken(p.media(call_id), 3)  # the greeting and "This call is recorded."
    assert p.client.get(url, headers=HEADERS).status_code == 404  # the call is not over
    p.emit(CallEnded(uuid.UUID(call_id), Outcome.COMPLETED))
    assert p.until(call_id, status="completed")["recording_available"] is True
    assert p.client.get(url, headers=HEADERS).content == b"RIFFfake"
    assert p.client.delete(url, headers=HEADERS).status_code == 204
    assert p.provider.recordings == {} and p.client.get(url, headers=HEADERS).status_code == 404


def test_history_filters(phones: Install) -> None:
    p = phones()
    call_id = p.dialed()

    def search(**query: Any) -> dict[str, Any]:
        return p.client.get("/api/v1/calls", params=query, headers=HEADERS).json()  # type: ignore[no-any-return]

    assert [c["id"] for c in search(phone_number="0300-1234599", active=True)["items"]] == [call_id]
    assert search(phone_number=NUMBER, direction="inbound", active=True)["total"] == 0


def test_health_reports_what_is_missing(phones: Install) -> None:
    p = phones(telephony_handoff_targets="")
    r = p.client.get("/api/v1/telephony/health")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    assert any("HANDOFF" in m for m in r.json()["messages"])
    p.provider.connected = False
    assert p.client.get("/api/v1/telephony/health").status_code == 503


def test_telephony_is_off_by_default(client: TestClient) -> None:
    r = client.get("/api/v1/telephony/health")
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert client.post("/api/v1/calls/outbound", json={}).status_code in (401, 503)


@pytest.mark.parametrize("reason", ["busy (SIP 486)", "rejected (SIP 603)", "rejected (SIP 403)", "congestion (SIP 503)"])
def test_busy_or_rejecting_colleague_returns_the_customer_to_the_ai(phones: Install, reason: str) -> None:
    """Never reported as a success: the customer is back with the AI and hears the honest line."""
    p = phones()
    call_id, _ = p.answered()
    assert p.post(call_id, "transfer", target="7002").status_code == 202
    assert p.get(call_id)["handoff_status"] != "completed"  # ringing is not a transfer
    p.emit(TransferFailed(uuid.UUID(call_id), reason))
    call = p.until(call_id, status="in_progress", handoff_status="failed")
    assert call["handoff_reason"] == reason
    p.spoken(p.media(call_id, 1), 1)
    p.listening(call_id)
