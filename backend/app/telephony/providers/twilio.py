"""Twilio Programmable Voice: REST for commands, signed webhooks for events,
and a Media Streams WebSocket (8 kHz mu-law) for the audio.

Twilio connects to us, so TELEPHONY_PUBLIC_URL must be reachable from the
internet. Twilio cannot hold a call whose audio is streamed to us, and its
recording API is not used here."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from xml.sax.saxutils import escape, quoteattr

import httpx
import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from app.core.logging import get_logger
from app.telephony.media import MediaClosedError, MediaStream, StreamResampler, ulaw_decode, ulaw_encode
from app.telephony.providers.base import (
    CallAnswered,
    CallEnded,
    CallIncoming,
    CallRinging,
    Capabilities,
    EventHandler,
    Outcome,
    ProviderStatus,
    TelephonyError,
    TelephonyProvider,
    TelephonyUnavailableError,
    TransferAnswered,
    TransferFailed,
)
from app.tts.audio import resample

logger = get_logger("app.telephony.twilio")

_API = "https://api.twilio.com/2010-04-01"
_MEDIA_TIMEOUT_S = 15
_OUTCOMES = {
    "completed": Outcome.COMPLETED,
    "busy": Outcome.BUSY,
    "no-answer": Outcome.NO_ANSWER,
    "canceled": Outcome.CANCELED,
    "failed": Outcome.FAILED,
}


def signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    """X-Twilio-Signature: HMAC-SHA1 of the URL followed by the sorted form fields."""
    payload = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


class TwilioMedia(MediaStream):
    def __init__(self, ws: WebSocket, stream_sid: str) -> None:
        super().__init__()
        self._ws = ws
        self._sid = stream_sid
        self._epoch = 0
        self._lock = asyncio.Lock()
        self.finished = asyncio.Event()

    async def _send(self, event: str, **fields: Any) -> None:
        try:
            await self._ws.send_json({"event": event, "streamSid": self._sid, **fields})
        except (RuntimeError, WebSocketDisconnect):
            raise MediaClosedError from None

    async def frames(self) -> AsyncIterator[bytes]:
        """Being cancelled does not close the stream: Twilio ends a call whose
        stream we close, and a transfer still needs that call."""
        upsample = StreamResampler(8000, 16_000)
        try:
            while True:
                message = json.loads(await self._ws.receive_text())
                kind = message.get("event")
                if kind == "media":
                    pcm = upsample.feed(ulaw_decode(base64.b64decode(message["media"]["payload"])))
                    if pcm:
                        yield pcm
                elif kind == "mark":
                    self.on_mark(message["mark"]["name"])
                elif kind == "stop":
                    break
        except (WebSocketDisconnect, RuntimeError):
            pass
        except (ValueError, KeyError):
            logger.warning("Invalid media message from Twilio; closing the stream")
        self.finished.set()

    async def play(self, samples: np.ndarray, sample_rate: int, *, start: str, end: str) -> None:
        epoch = self._epoch

        def convert() -> bytes:
            pcm = np.clip(resample(samples, sample_rate, 8000), -1.0, 1.0) * 32767
            return ulaw_encode(pcm.astype(np.int16))

        async with self._lock:
            data = await asyncio.to_thread(convert)
            if epoch != self._epoch:
                return
            await self._send("mark", mark={"name": start})
            for i in range(0, len(data), 4000):
                if epoch != self._epoch:
                    return
                await self._send("media", media={"payload": base64.b64encode(data[i : i + 4000]).decode()})
            await self._send("mark", mark={"name": end})

    async def clear(self) -> None:
        self._epoch += 1
        await self._send("clear")

    async def close(self) -> None:
        self._epoch += 1
        self.finished.set()


@dataclass
class _Call:
    call_id: uuid.UUID
    sid: str = ""
    answered: bool = False
    rejected: bool = False
    transferring: bool = False
    transfer_confirmed: bool = False
    media: asyncio.Future[TwilioMedia] | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)


class TwilioProvider(TelephonyProvider):
    name = "twilio"
    capabilities = Capabilities(hold=False, transfer=True, recording=False)

    def __init__(
        self, *, account_sid: str, auth_token: str, public_url: str, webhook_prefix: str, max_call_s: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = auth_token
        parts = urlsplit(public_url.rstrip("/"))
        # Twilio signs https URLs without the port.
        self._signed_base = urlunsplit((parts.scheme, parts.hostname or "", parts.path, "", ""))
        self._base = public_url.rstrip("/") + webhook_prefix
        self._max_call_s = max_call_s
        self._account = f"/Accounts/{account_sid}"
        self._http = httpx.AsyncClient(
            base_url=_API, auth=(account_sid, auth_token), timeout=10, transport=transport
        )
        self._calls: dict[uuid.UUID, _Call] = {}
        self._by_sid: dict[str, uuid.UUID] = {}
        self._on_event: EventHandler | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    async def start(self, on_event: EventHandler) -> None:
        self._on_event = on_event

    async def stop(self) -> None:
        for call_id in list(self._calls):
            try:
                await self.hangup(call_id)
            except TelephonyError:
                pass
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._http.aclose()

    async def status(self) -> ProviderStatus:
        try:
            account = await self._request("GET", f"{self._account}.json")
        except TelephonyError as exc:
            return ProviderStatus(False, exc.message)
        active = account.get("status") == "active"
        return ProviderStatus(active, None if active else "The Twilio account is not active.", can_dial_numbers=active)

    async def _request(self, method: str, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = await self._http.request(method, path, data=data)
        except httpx.HTTPError as exc:
            raise TelephonyUnavailableError(f"Twilio is not reachable ({type(exc).__name__}).") from None
        if response.status_code >= 400:
            try:
                body = response.json()
                detail = f"{body.get('message')} (code {body.get('code')})"
            except ValueError:
                detail = f"HTTP {response.status_code}"
            raise TelephonyError(f"Twilio refused the request: {detail[:200]}")
        return response.json()  # type: ignore[no-any-return]

    def _get(self, call_id: uuid.UUID) -> _Call:
        call = self._calls.get(call_id)
        if call is None:
            raise TelephonyError("The call has already ended.")
        return call

    async def _emit(self, event: Any) -> None:
        assert self._on_event is not None
        await self._on_event(event)

    def _emit_later(self, event: Any) -> None:
        task = asyncio.create_task(self._emit(event))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --- commands ------------------------------------------------------------------------

    async def dial(self, call_id: uuid.UUID, target: str, *, caller_id: str, ring_timeout_s: int) -> str:
        if not caller_id:
            raise TelephonyError("TELEPHONY_CALLER_ID must be a number of your Twilio account.")
        call = self._calls[call_id] = _Call(call_id)
        hook = f"{self._base}/{call_id}/webhook"
        try:
            created = await self._request("POST", f"{self._account}/Calls.json", {
                "To": target,
                "From": caller_id,
                "Url": f"{hook}/answered",
                "StatusCallback": f"{hook}/status",
                "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
                "Timeout": ring_timeout_s,
                "TimeLimit": self._max_call_s,
            })
        except TelephonyError:
            self._calls.pop(call_id, None)
            raise
        call.sid = created["sid"]
        self._by_sid[call.sid] = call_id
        return call.sid

    async def answer(self, call_id: uuid.UUID) -> None:
        self._get(call_id).answered = True  # the webhook's reply answers the call

    async def reject(self, call_id: uuid.UUID) -> None:
        self._get(call_id).rejected = True

    async def hangup(self, call_id: uuid.UUID) -> None:
        call = self._calls.get(call_id)
        if call is None or not call.sid:
            return
        await self._request("POST", f"{self._account}/Calls/{call.sid}.json", {"Status": "completed"})

    def release(self, call_id: uuid.UUID) -> None:
        self._forget(call_id)

    async def open_media(self, call_id: uuid.UUID) -> MediaStream:
        call = self._get(call_id)
        waiting = self._expect_media(call)
        try:
            return await asyncio.wait_for(asyncio.shield(waiting), timeout=_MEDIA_TIMEOUT_S)
        except TimeoutError:
            raise TelephonyUnavailableError("Twilio did not connect the call's audio.") from None

    def _expect_media(self, call: _Call) -> asyncio.Future[TwilioMedia]:
        """The stream may connect before or after `open_media` is called."""
        done = call.media is not None and call.media.done() and (
            call.media.cancelled() or call.media.result().finished.is_set()
        )
        if call.media is None or done:
            call.media = asyncio.get_running_loop().create_future()
        return call.media

    async def transfer(self, call_id: uuid.UUID, target: str, *, caller_id: str, timeout_s: int) -> None:
        call = self._get(call_id)
        call.transferring, call.transfer_confirmed = True, False
        hook = f"{self._base}/{call_id}/webhook"
        # The caller ID attribute is only valid with one of our own numbers.
        caller = f" callerId={quoteattr(caller_id)}" if caller_id else ""
        twiml = (
            f"<Response><Dial timeout=\"{timeout_s}\" action={quoteattr(hook + '/transfer-result')}{caller}>"
            f"<Number statusCallback={quoteattr(hook + '/transfer-status')} statusCallbackEvent=\"answered\">"
            f"{escape(target)}</Number></Dial></Response>"
        )
        try:
            await self._request("POST", f"{self._account}/Calls/{call.sid}.json", {"Twiml": twiml})
        except TelephonyError as exc:
            call.transferring = False
            self._emit_later(TransferFailed(call_id, exc.message))
            return
        # The new instructions ended the old stream; the AI gets a new one if nobody answers.
        self._drop_media(call)

    def _drop_media(self, call: _Call) -> None:
        if call.media is not None and call.media.done() and not call.media.cancelled():
            call.media.result().finished.set()

    # --- webhooks ---------------------------------------------------------------------------

    def is_authentic(self, path: str, query: str, params: Mapping[str, str], given: str | None) -> bool:
        url = self._signed_base + path + (f"?{query}" if query else "")
        return bool(given) and hmac.compare_digest(signature(self._token, url, params), given or "")

    def media_token(self, call_id: uuid.UUID) -> str:
        """Proves that a media connection belongs to TwiML we issued for this call."""
        return hmac.new(self._token.encode(), f"media:{call_id}".encode(), hashlib.sha256).hexdigest()

    def _stream_twiml(self, call_id: uuid.UUID) -> str:
        url = self._base.replace("https://", "wss://", 1) + "/media"
        return (
            f"<Response><Connect><Stream url={quoteattr(url)}>"
            f"<Parameter name=\"call\" value=\"{call_id}\"/>"
            f"<Parameter name=\"token\" value=\"{self.media_token(call_id)}\"/>"
            "</Stream></Connect></Response>"
        )

    async def incoming(self, params: Mapping[str, str]) -> str:
        sid = params.get("CallSid", "")
        known = self._by_sid.get(sid)
        if known is None:  # otherwise Twilio is repeating the request
            call = _Call(uuid.uuid4(), sid)
            self._calls[call.call_id] = call
            self._by_sid[sid] = known = call.call_id
            await self._emit(CallIncoming(known, params.get("From") or "anonymous", params.get("To", ""), sid))
        current = self._calls.get(known)
        if current is None or current.rejected or not current.answered:
            self._forget(known)
            return "<Response><Reject reason=\"busy\"/></Response>"
        return self._stream_twiml(known)

    async def webhook(self, call_id: uuid.UUID, kind: str, params: Mapping[str, str]) -> str:
        """Returns the TwiML Twilio should run next."""
        empty = "<Response/>"
        call = self._calls.get(call_id)
        if call is None:
            return "<Response><Hangup/></Response>" if kind in ("answered", "transfer-result") else empty
        if kind == "answered":
            if not call.answered:
                call.answered = True
                await self._emit(CallAnswered(call_id))
            return self._stream_twiml(call_id)
        if kind == "status":
            await self._on_status(call, params)
        elif kind == "transfer-status":
            if params.get("CallStatus") == "in-progress":
                await self._confirm_transfer(call)
        elif kind == "transfer-result":
            status = params.get("DialCallStatus", "failed")
            call.transferring = False
            if status in ("completed", "answered"):
                await self._confirm_transfer(call)
                return "<Response><Hangup/></Response>"
            await self._emit(TransferFailed(call_id, status))
            return self._stream_twiml(call_id)
        return empty

    async def _confirm_transfer(self, call: _Call) -> None:
        if not call.transfer_confirmed:
            call.transfer_confirmed = True
            await self._emit(TransferAnswered(call.call_id))

    async def _on_status(self, call: _Call, params: Mapping[str, str]) -> None:
        status = params.get("CallStatus", "")
        if status == "ringing":
            return await self._emit(CallRinging(call.call_id))
        outcome = _OUTCOMES.get(status)
        if outcome is None:
            return
        sip = params.get("SipResponseCode")
        # Twilio reports a declined call as "no-answer"; only the SIP code tells them apart.
        if outcome is Outcome.NO_ANSWER and sip in ("603", "607", "608"):
            outcome = Outcome.REJECTED
        self._forget(call.call_id)
        await self._emit(CallEnded(call.call_id, outcome, f"SIP {sip}" if sip else status))

    def _forget(self, call_id: uuid.UUID) -> None:
        call = self._calls.pop(call_id, None)
        if call is not None:
            self._by_sid.pop(call.sid, None)
            self._drop_media(call)

    async def serve_media(self, ws: WebSocket) -> None:
        """Runs for as long as Twilio keeps this audio connection open."""
        try:
            async with asyncio.timeout(10):
                while True:
                    message = json.loads(await ws.receive_text())
                    if message.get("event") == "start":
                        break
            start = message["start"]
            custom = start.get("customParameters") or {}
            call_id = uuid.UUID(custom.get("call", ""))
        except (TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            return await ws.close(code=1008)
        except WebSocketDisconnect:
            return
        call = self._calls.get(call_id)
        token_ok = hmac.compare_digest(str(custom.get("token", "")).encode(), self.media_token(call_id).encode())
        if call is None or not token_ok or start.get("callSid") != call.sid:
            logger.warning("Refused an unauthenticated media connection")
            return await ws.close(code=1008)
        media = TwilioMedia(ws, str(message.get("streamSid") or start.get("streamSid") or ""))
        waiting = self._expect_media(call)
        if waiting.done():
            return await ws.close(code=1008)  # this call already has its audio
        waiting.set_result(media)
        await media.finished.wait()
        try:
            await ws.close()
        except RuntimeError:
            pass  # already closed by Twilio
