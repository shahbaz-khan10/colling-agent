"""Telephony rules that need neither a database nor a telephone."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import numpy as np
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.hours import is_open, parse_weekly_hours
from app.telephony.intents import Intent, detect
from app.telephony.media import StreamResampler, ulaw_decode, ulaw_encode
from app.telephony.numbers import NumberNotAllowedError, callable_number, normalize
from app.telephony.providers import build_provider
from app.telephony.providers.asterisk import AsteriskProvider, outcome_of
from app.telephony.providers.base import CallEnded, CallIncoming, Outcome


def settings(**values: object) -> Settings:
    values = {"database_url": "postgresql+psycopg://u:p@localhost/x", **values}
    return Settings(_env_file=None, **values)  # type: ignore[call-arg, arg-type]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Can I talk to a real person please?", Intent.HUMAN),
        ("I want to speak with your manager", Intent.HUMAN),
        ("Human please.", Intent.HUMAN),
        ("Transfer me", Intent.HUMAN),
        ("Are you a real person?", None),
        ("I don't want to talk to a human", None),
        ("I talked to someone yesterday", None),
        ("Do you have an agent in Lahore?", None),
        ("Please stop calling me", Intent.STOP_CALLING),
        ("Don’t ever call me again", Intent.STOP_CALLING),
        ("Take me off your list", Intent.STOP_CALLING),
        ("Don't call me before five", None),
        ("Can someone call me?", None),
    ],
)
def test_intents(text: str, expected: Intent | None) -> None:
    assert detect(text) is expected


def test_hours() -> None:
    hours = "Mon-Fri 09:00-18:00, Sat 10:00-14:00"
    assert is_open(hours, datetime(2026, 12, 17, 9, 0))  # Thursday
    assert not is_open(hours, datetime(2026, 12, 17, 18, 0))
    assert is_open(hours, datetime(2026, 12, 19, 13, 59)) and not is_open(hours, datetime(2026, 12, 20, 12, 0))
    assert is_open("", datetime(2026, 12, 20, 3, 0))
    assert is_open("Sat-Mon 00:00-24:00", datetime(2026, 12, 20, 23, 59, 59))
    for bad in ("Mon 9-5", "Xyz 09:00-17:00", "Mon 18:00-09:00", "Mon 09:00-25:00"):
        with pytest.raises(ValueError):
            parse_weekly_hours(bad)


def test_numbers() -> None:
    s = settings(telephony_test_extensions="7001")
    assert callable_number("0300-1234567", s) == "+923001234567"
    assert callable_number("+92 300 1234567", s) == "+923001234567"
    assert callable_number("7001", s) == "7001"
    with pytest.raises(NumberNotAllowedError):
        callable_number("+92 900 12345", s)  # premium rate
    # The same caller is recognised however the network writes the number.
    assert normalize("03001234567", s) == normalize("+923001234567", s)
    assert normalize("", s) == "anonymous"


def test_mu_law_codec() -> None:
    x = np.arange(-32_000, 32_000, 7).astype(np.int16)
    error = np.abs(ulaw_decode(ulaw_encode(x)).astype(int) - x)
    assert np.all(error <= np.maximum(8, np.abs(x.astype(int)) / 16))
    # Known values of ITU-T G.711.
    assert ulaw_encode(np.array([0, 32767], dtype=np.int16)) == b"\xff\x80"


def test_streaming_resampler_has_no_seams() -> None:
    tone = (np.sin(2 * np.pi * 440 * np.arange(8000) / 8000) * 10_000).astype(np.int16)
    resampler = StreamResampler(8000, 16_000)
    out = b"".join(resampler.feed(tone[i : i + 160]) for i in range(0, 8000, 160))
    y = np.frombuffer(out, dtype=np.int16).astype(float)
    assert abs(len(y) - 16_000) < 400
    middle = y[2000:-2000]
    assert np.abs(np.diff(middle)).max() < 2 * np.pi * 440 / 16_000 * 10_000 * 1.1  # a click would be a jump


@pytest.mark.parametrize(
    ("cause", "sip", "answered", "external", "expected"),
    [
        (17, 486, False, True, Outcome.BUSY),
        (21, 603, False, True, Outcome.REJECTED),
        (21, 403, False, True, Outcome.FAILED),  # the phone company refused us, not the customer
        (19, 480, False, True, Outcome.NO_ANSWER),
        (1, 404, False, True, Outcome.FAILED),
        (16, None, True, True, Outcome.COMPLETED),
    ],
)
def test_asterisk_outcomes(cause: int, sip: int | None, answered: bool, external: bool, expected: Outcome) -> None:
    assert outcome_of(cause, sip, answered=answered, external=external)[0] is expected


@pytest.mark.parametrize("answered", [True, False])
def test_asterisk_reports_an_incoming_caller_hanging_up(answered: bool) -> None:
    """Asterisk sends no ChannelDestroyed for calls it did not place for us."""
    events: list[Any] = []

    async def scenario() -> None:
        provider = AsteriskProvider(url="http://127.0.0.1:1", username="u", password="p", app="a")

        async def on_event(event: Any) -> None:
            events.append(event)

        provider._on_event = on_event
        channel = {"id": "171.1", "name": "PJSIP/trunk-01", "caller": {"number": "+923001234599"}}
        provider._dispatch({"type": "StasisStart", "args": ["inbound", "+922112345678"], "channel": channel})
        await asyncio.sleep(0)
        next(iter(provider._calls.values())).answered = answered
        provider._dispatch({"type": "StasisEnd", "channel": channel})
        await asyncio.sleep(0.01)
        assert provider._calls == {}

    asyncio.run(scenario())
    incoming, ended = events
    assert isinstance(incoming, CallIncoming) and isinstance(ended, CallEnded)
    assert (incoming.from_number, incoming.to_number) == ("+923001234599", "+922112345678")
    assert ended.call_id == incoming.call_id
    assert ended.outcome is (Outcome.COMPLETED if answered else Outcome.CANCELED)



@pytest.mark.parametrize(
    ("answer", "expected"),
    [({"state": "online"}, True), ({"state": "offline"}, False), ({"state": "unknown"}, None), (None, False)],
)
def test_asterisk_knows_whether_a_desk_phone_is_logged_in(answer: Any, expected: bool | None) -> None:
    """ARI reports a PJSIP phone "offline" while no softphone is registered (ringing it would fail
    with "Allocation failed"); a missing endpoint (404) cannot ring either."""
    asked: list[str] = []

    async def scenario() -> bool | None:
        provider = AsteriskProvider(url="http://127.0.0.1:1", username="u", password="p", app="a")
        provider._connected.set()

        async def request(method: str, path: str, **params: Any) -> Any:
            asked.append(f"{method} {path}")
            return answer

        provider._request = request  # type: ignore[method-assign]
        return await provider.target_available("7002")

    assert asyncio.run(scenario()) is expected
    assert asked == ["GET /endpoints/PJSIP/7002"]


def test_asterisk_does_not_guess_about_numbers_on_the_trunk() -> None:
    provider = AsteriskProvider(url="http://127.0.0.1:1", username="u", password="p", app="a")
    provider._connected.set()
    assert asyncio.run(provider.target_available("+923001234567")) is None


@pytest.mark.parametrize(
    "values",
    [
        {"telephony_provider": "asterisk"},  # no password
        {"telephony_provider": "twilio", "twilio_account_sid": "AC1", "twilio_auth_token": "x"},  # no public URL
        {"telephony_api_key": "short"},
        {"telephony_outbound_greeting": "Hi, this is Sarah from {company}."},  # hides that it is an AI
        {"telephony_timezone": "Mars/Base"},
        {"telephony_outbound_hours": "always"},
    ],
)
def test_unsafe_settings_are_refused(values: dict[str, str]) -> None:
    settings()  # valid without them
    with pytest.raises(ValidationError, match="(?i)telephony|asterisk|twilio"):
        settings(**values)


def test_telephony_is_off_unless_configured() -> None:
    assert build_provider(settings()) is None
