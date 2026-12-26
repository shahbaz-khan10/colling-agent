"""Asterisk (22.8+) over its REST interface (ARI).

Three connections, all opened by us, so Asterisk needs no route back:
- REST: commands (dial, answer, bridge, hang up)
- one events WebSocket: what happens to our calls
- one media WebSocket per call (chan_websocket): the audio as 16 kHz PCM, both
  ways, in real time. Asterisk does the codec conversion of the phone line and
  the 20 ms packet timing, confirms playback with marks, and drops queued
  speech at once when the customer interrupts.

Each call has a mixing bridge: customer + media, or customer + colleague
after a transfer. Our channel ids contain the call id: call-, media-, agent-."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import numpy as np
import websockets
from websockets.asyncio.client import ClientConnection

from app.core.logging import get_logger
from app.telephony.media import MediaClosedError, MediaStream
from app.telephony.providers.base import (
    CallAnswered,
    CallEnded,
    CallEvent,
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
from app.tts.audio import resample, to_pcm16

logger = get_logger("app.telephony.asterisk")

_RATE = 16_000
_CHUNK = _RATE  # bytes: 0.5 s of audio per message (Asterisk's limit is 65,500 bytes)
_OURS = re.compile(r"^(call|media|agent)-([0-9a-f-]{36})(?:-\d+)?$")
_NOBODY = uuid.UUID(int=0)


class AsteriskMedia(MediaStream):
    def __init__(self, ws: ClientConnection) -> None:
        super().__init__()
        self._ws = ws
        self._can_send = asyncio.Event()
        self._can_send.set()
        self._epoch = 0  # increases when queued speech is dropped
        self._lock = asyncio.Lock()

    async def _command(self, command: str, **fields: Any) -> None:
        await self._send(json.dumps({"command": command, **fields}))

    async def _send(self, message: str | bytes) -> None:
        try:
            await self._ws.send(message)
        except websockets.ConnectionClosed:
            raise MediaClosedError from None

    async def frames(self) -> AsyncIterator[bytes]:
        try:
            async for message in self._ws:
                if isinstance(message, bytes):
                    yield message
                else:
                    self._on_control(message)
        except websockets.ConnectionClosed:
            return
        finally:
            self._can_send.set()

    def _on_control(self, message: str) -> None:
        try:
            event = json.loads(message)
        except json.JSONDecodeError:
            logger.warning("Unexpected media message from Asterisk")
            return
        kind = event.get("event")
        if kind == "MEDIA_MARK_PROCESSED":
            self.on_mark(str(event.get("correlation_id", "")))
        elif kind == "MEDIA_XOFF":  # ~18 s queued: wait
            self._can_send.clear()
        elif kind == "MEDIA_XON":
            self._can_send.set()

    async def play(self, samples: np.ndarray, sample_rate: int, *, start: str, end: str) -> None:
        epoch = self._epoch
        async with self._lock:
            pcm = await asyncio.to_thread(lambda: to_pcm16(resample(samples, sample_rate, _RATE)))
            if epoch != self._epoch:
                return
            await self._command("MARK_MEDIA", correlation_id=start)
            # Buffering lets Asterisk cut our pieces into exact 20 ms frames.
            await self._command("START_MEDIA_BUFFERING")
            for i in range(0, len(pcm), _CHUNK):
                await self._can_send.wait()
                if epoch != self._epoch:
                    return  # interrupted while sending; FLUSH_MEDIA also ended the buffering
                await self._send(pcm[i : i + _CHUNK])
            await self._command("STOP_MEDIA_BUFFERING")
            await self._command("MARK_MEDIA", correlation_id=end)

    async def clear(self) -> None:
        self._epoch += 1
        self._can_send.set()
        await self._command("FLUSH_MEDIA")

    async def close(self) -> None:
        self._epoch += 1
        self._can_send.set()
        await self._ws.close()


@dataclass
class _Call:
    call_id: uuid.UUID
    channel: str
    external: bool  # through the trunk (a real number), not an internal extension
    answered: bool = False
    hanging_up: bool = False
    bridge: str | None = None
    media_channel: str | None = None
    media: AsteriskMedia | None = None
    agent_channel: str | None = None
    agent_answered: bool = False
    counter: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def outcome_of(cause: int, tech_cause: int | None, *, answered: bool, external: bool) -> tuple[Outcome, str]:
    """Translate Asterisk's hang-up cause (Q.850) and the SIP response code."""
    sip = f"SIP {tech_cause}" if tech_cause else f"cause {cause}"
    if answered:
        return Outcome.COMPLETED, sip
    if external and tech_cause in (401, 403, 407):
        # The phone company refused us (account, caller ID, destination); the customer never knew.
        return Outcome.FAILED, f"Refused by the phone network ({sip})"
    if cause == 17:
        return Outcome.BUSY, sip
    if cause == 21:
        return Outcome.REJECTED, sip
    if cause in (18, 19):
        return Outcome.NO_ANSWER, sip
    return Outcome.FAILED, f"The call could not be connected ({sip})"


class AsteriskProvider(TelephonyProvider):
    name = "asterisk"
    capabilities = Capabilities(hold=True, transfer=True, recording=True)

    def __init__(self, *, url: str, username: str, password: str, app: str, reconnect_grace_s: float = 10.0) -> None:
        self._url = url.rstrip("/")
        self._ws_url = re.sub(r"^http", "ws", self._url)
        self._app = app
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self._auth = {"Authorization": f"Basic {token}"}
        self._http = httpx.AsyncClient(base_url=f"{self._url}/ari", auth=(username, password), timeout=10)
        self._calls: dict[uuid.UUID, _Call] = {}
        self._by_channel: dict[str, uuid.UUID] = {}
        self._on_event: EventHandler | None = None
        self._task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._connected = asyncio.Event()
        self._grace_s = reconnect_grace_s
        self._error: str | None = "Not connected yet"

    # --- connection --------------------------------------------------------------------

    async def start(self, on_event: EventHandler) -> None:
        self._on_event = on_event
        self._task = asyncio.create_task(self._run())
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=3)
        except TimeoutError:
            logger.warning("Asterisk is not reachable yet; retrying in the background: %s", self._error)

    async def stop(self) -> None:
        for call_id in list(self._calls):
            try:
                await self.hangup(call_id)
            except TelephonyError:
                pass
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._http.aclose()

    async def _run(self) -> None:
        delay = 1.0
        lost: asyncio.Task[None] | None = None
        while True:
            try:
                async with websockets.connect(
                    f"{self._ws_url}/ari/events?app={self._app}", additional_headers=self._auth, open_timeout=5
                ) as ws:
                    await self._reconcile()
                    self._connected.set()
                    self._error, delay = None, 1.0
                    if lost is not None:
                        lost.cancel()
                        lost = None
                    logger.info("Connected to Asterisk")
                    async for message in ws:
                        try:
                            self._dispatch(json.loads(message))
                        except Exception:  # noqa: BLE001 - one bad event must not stop the others
                            logger.exception("Could not handle an Asterisk event")
                self._error = "Asterisk closed the connection"
            except asyncio.CancelledError:
                raise
            except websockets.InvalidStatus as exc:
                code = exc.response.status_code
                self._error = "Asterisk refused the ARI user or password" if code == 401 else f"Asterisk answered HTTP {code}"
            except (OSError, TimeoutError, websockets.WebSocketException, TelephonyError) as exc:
                self._error = f"Asterisk is not reachable ({type(exc).__name__})"
            if self._connected.is_set():
                logger.warning("Lost the connection to Asterisk: %s", self._error)
                self._connected.clear()
                lost = self._spawn(self._give_up_calls())
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)

    async def _give_up_calls(self) -> None:
        await asyncio.sleep(self._grace_s)
        for call in list(self._calls.values()):
            await self._lost(call)

    async def _lost(self, call: _Call) -> None:
        await self._finish(call, Outcome.COMPLETED if call.answered else Outcome.FAILED, "provider_disconnected")

    async def _reconcile(self) -> None:
        """After (re)connecting: calls that ended meanwhile, and leftovers of an earlier run."""
        channels = {c["id"] for c in await self._request("GET", "/channels")}
        for call in list(self._calls.values()):
            if call.channel not in channels:
                await self._lost(call)
        for channel in channels:
            match = _OURS.match(channel)
            if match and uuid.UUID(match[2]) not in self._calls:
                logger.warning("Hanging up a leftover call from an earlier run")
                await self._request("DELETE", f"/channels/{channel}", missing_ok=True)

    async def status(self) -> ProviderStatus:
        if not self._connected.is_set():
            return ProviderStatus(False, self._error)
        try:
            endpoint = await self._request("GET", "/endpoints/PJSIP/trunk", missing_ok=True)
        except TelephonyError as exc:
            return ProviderStatus(False, exc.message)
        if not endpoint:
            return ProviderStatus(True, "No SIP trunk is configured: only internal extensions can be called.")
        online = endpoint.get("state") != "offline"
        return ProviderStatus(True, None if online else "The SIP trunk is offline.", can_dial_numbers=online)

    async def _request(self, method: str, path: str, *, missing_ok: bool = False, **params: Any) -> Any:
        try:
            response = await self._http.request(method, path, params=params or None)
        except httpx.HTTPError as exc:
            raise TelephonyUnavailableError(f"Asterisk is not reachable ({type(exc).__name__}).") from None
        if missing_ok and response.status_code in (404, 409):
            return None
        if response.status_code >= 400:
            try:
                detail = str(response.json().get("message") or response.json().get("error"))
            except ValueError:
                detail = f"HTTP {response.status_code}"
            raise TelephonyError(f"Asterisk refused the request: {detail[:200]}")
        return response.json() if response.content else None

    # --- events ---------------------------------------------------------------------------

    def _emit(self, event: CallEvent) -> None:
        # Tasks start in creation order, and the service handles the events of one call in order.
        assert self._on_event is not None
        self._spawn(self._on_event(event))

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("Handling a call event failed", exc_info=exc)

    def _dispatch(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        channel = event.get("channel") or {}
        channel_id = channel.get("id", "")
        if kind == "StasisStart" and (event.get("args") or [""])[0] == "inbound":
            return self._on_incoming(channel, event["args"])
        call = self._calls.get(self._by_channel.get(channel_id, _NOBODY))
        if call is None:
            return
        if channel_id == call.channel:
            if kind == "StasisStart" and not call.answered:
                call.answered = True
                self._emit(CallAnswered(call.call_id))
            elif kind == "ChannelStateChange" and channel.get("state") == "Ringing":
                self._emit(CallRinging(call.call_id))
            elif kind == "ChannelDestroyed":
                outcome, reason = outcome_of(
                    int(event.get("cause") or 0), event.get("tech_cause"), answered=call.answered, external=call.external
                )
                if call.hanging_up and not call.answered:
                    outcome, reason = Outcome.CANCELED, "canceled"
                self._spawn(self._finish(call, outcome, reason))
            elif kind == "StasisEnd":
                # For incoming calls this is the last event we get: Asterisk only
                # reports ChannelDestroyed for channels that we created.
                self._spawn(self._finish(call, Outcome.COMPLETED if call.answered else Outcome.CANCELED, None))
        elif channel_id == call.agent_channel:
            if kind == "StasisStart":
                self._spawn(self._connect_agent(call, channel_id))
            elif kind == "ChannelDestroyed":
                self._by_channel.pop(channel_id, None)
                call.agent_channel = None
                if call.agent_answered:  # the colleague hung up: the call is over
                    self._spawn(self.hangup(call.call_id))
                else:
                    outcome, reason = outcome_of(
                        int(event.get("cause") or 0), event.get("tech_cause"), answered=False, external=False
                    )
                    self._spawn(self._transfer_failed(call, f"{outcome.value} ({reason})"))

    def _on_incoming(self, channel: dict[str, Any], args: list[str]) -> None:
        call = _Call(uuid.uuid4(), channel["id"], external=channel.get("name", "").startswith("PJSIP/trunk"))
        self._calls[call.call_id] = call
        self._by_channel[call.channel] = call.call_id
        number = (channel.get("caller") or {}).get("number") or "anonymous"
        self._emit(CallIncoming(call.call_id, number, args[1] if len(args) > 1 else "", call.channel))

    async def _finish(self, call: _Call, outcome: Outcome, reason: str | None) -> None:
        if self._calls.pop(call.call_id, None) is None:
            return
        for channel in (call.channel, call.agent_channel, call.media_channel):
            if channel:
                self._by_channel.pop(channel, None)
        assert self._on_event is not None
        await self._on_event(CallEnded(call.call_id, outcome, reason))
        try:
            if call.media is not None:
                await call.media.close()
            for channel in (call.agent_channel, call.media_channel):
                if channel:
                    await self._request("DELETE", f"/channels/{channel}", missing_ok=True)
            if call.bridge:
                await self._request("DELETE", f"/bridges/{call.bridge}", missing_ok=True)
        except TelephonyError:
            pass  # Asterisk is gone; so are its channels

    def _get(self, call_id: uuid.UUID) -> _Call:
        call = self._calls.get(call_id)
        if call is None:
            raise TelephonyError("The call has already ended.")
        return call

    # --- commands ---------------------------------------------------------------------------

    @staticmethod
    def _endpoint(target: str) -> tuple[str, bool]:
        """+92... goes through the trunk; a short extension is a phone registered here."""
        return (f"PJSIP/{target}@trunk", True) if target.startswith("+") else (f"PJSIP/{target}", False)

    async def dial(self, call_id: uuid.UUID, target: str, *, caller_id: str, ring_timeout_s: int) -> str:
        if not self._connected.is_set():
            raise TelephonyUnavailableError(self._error or "Asterisk is not connected.")
        endpoint, external = self._endpoint(target)
        call = _Call(call_id, f"call-{call_id}", external=external)
        self._calls[call_id] = call
        self._by_channel[call.channel] = call_id
        params: dict[str, Any] = {"callerId": caller_id} if caller_id else {}
        try:
            await self._request(
                "POST", "/channels", endpoint=endpoint, app=self._app, appArgs="outbound",
                channelId=call.channel, timeout=ring_timeout_s, **params,
            )
        except TelephonyError:
            self._calls.pop(call_id, None)
            self._by_channel.pop(call.channel, None)
            raise
        return call.channel

    async def answer(self, call_id: uuid.UUID) -> None:
        call = self._get(call_id)
        await self._request("POST", f"/channels/{call.channel}/answer")
        call.answered = True

    async def reject(self, call_id: uuid.UUID) -> None:
        call = self._get(call_id)
        await self._request("DELETE", f"/channels/{call.channel}", missing_ok=True, reason="busy")

    async def hangup(self, call_id: uuid.UUID) -> None:
        call = self._calls.get(call_id)
        if call is None:
            return
        call.hanging_up = True
        await self._request("DELETE", f"/channels/{call.channel}", missing_ok=True, reason="normal")

    async def open_media(self, call_id: uuid.UUID) -> MediaStream:
        call = self._get(call_id)
        async with call.lock:
            await self._close_media(call)
            await self._ensure_bridge(call)
            call.counter += 1
            channel = f"media-{call_id}-{call.counter}"
            created = await self._request(
                "POST", "/channels/externalMedia", app=self._app, channelId=channel, external_host="INCOMING",
                transport="websocket", encapsulation="none", connection_type="server", format="slin16",
                transport_data="f(json)",
            )
            call.media_channel = channel
            connection = created["channelvars"]["MEDIA_WEBSOCKET_CONNECTION_ID"]
            try:
                ws = await websockets.connect(
                    f"{self._ws_url}/media/{connection}", subprotocols=["media"],  # type: ignore[list-item]
                    additional_headers=self._auth, open_timeout=5, compression=None,
                )
            except (OSError, TimeoutError, websockets.WebSocketException) as exc:
                raise TelephonyUnavailableError(f"The call's audio could not be connected ({type(exc).__name__}).") from None
            call.media = AsteriskMedia(ws)
            await self._request("POST", f"/bridges/{call.bridge}/addChannel", channel=channel)
            return call.media

    async def _ensure_bridge(self, call: _Call) -> None:
        if call.bridge is None:
            bridge = f"bridge-{call.call_id}"
            await self._request("POST", f"/bridges/{bridge}", type="mixing")
            call.bridge = bridge
            await self._request("POST", f"/bridges/{bridge}/addChannel", channel=call.channel)

    async def _close_media(self, call: _Call) -> None:
        media, channel = call.media, call.media_channel
        call.media = call.media_channel = None
        if media is not None:
            await media.close()
        if channel is not None:
            await self._request("DELETE", f"/channels/{channel}", missing_ok=True)

    async def hold(self, call_id: uuid.UUID) -> None:
        call = self._get(call_id)
        async with call.lock:
            await self._close_media(call)
            await self._ensure_bridge(call)
            await self._request("POST", f"/bridges/{call.bridge}/moh")

    async def resume(self, call_id: uuid.UUID) -> None:
        call = self._get(call_id)
        await self._request("DELETE", f"/bridges/{call.bridge}/moh", missing_ok=True)

    # --- transfer ------------------------------------------------------------------------------

    async def transfer(self, call_id: uuid.UUID, target: str, *, caller_id: str, timeout_s: int) -> None:
        await self.hold(call_id)  # the customer hears music while the colleague's phone rings
        call = self._get(call_id)
        call.counter += 1
        agent = f"agent-{call_id}-{call.counter}"
        call.agent_channel, call.agent_answered = agent, False
        self._by_channel[agent] = call_id
        endpoint, _ = self._endpoint(target)
        params: dict[str, Any] = {"callerId": caller_id} if caller_id else {}
        try:
            await self._request(
                "POST", "/channels", endpoint=endpoint, app=self._app, appArgs="transfer",
                channelId=agent, timeout=timeout_s, **params,
            )
        except TelephonyError as exc:
            self._by_channel.pop(agent, None)
            if call.agent_channel == agent:
                call.agent_channel = None
                self._spawn(self._transfer_failed(call, exc.message))

    async def target_available(self, target: str) -> bool | None:
        """A phone registered here is "online" only while a softphone is logged in to it. Without
        one, ringing it fails at once ("Allocation failed"). Numbers on the trunk cannot be checked."""
        endpoint, external = self._endpoint(target)
        if external or not self._connected.is_set():
            return None
        try:
            found = await self._request("GET", f"/endpoints/{endpoint}", missing_ok=True)
        except TelephonyError as exc:
            logger.warning("Could not check whether %s is reachable: %s", target, exc.message)
            return None
        if found is None:
            return False  # no such phone
        state = str(found.get("state") or "unknown")
        return {"online": True, "offline": False}.get(state)

    async def _connect_agent(self, call: _Call, agent: str) -> None:
        try:
            await self.resume(call.call_id)
            await self._request("POST", f"/bridges/{call.bridge}/addChannel", channel=agent)
        except TelephonyError as exc:
            logger.warning("The colleague answered but could not be connected: %s", exc.message)
            try:  # its ChannelDestroyed event then reports the failed transfer
                await self._request("DELETE", f"/channels/{agent}", missing_ok=True)
            except TelephonyError:
                pass
            return
        call.agent_answered = True
        self._emit(TransferAnswered(call.call_id))

    async def _transfer_failed(self, call: _Call, reason: str) -> None:
        if call.call_id not in self._calls:
            return  # the customer hung up while waiting
        try:
            await self.resume(call.call_id)
        except TelephonyError:
            pass
        self._emit(TransferFailed(call.call_id, reason))

    # --- recording -------------------------------------------------------------------------------

    async def start_recording(self, call_id: uuid.UUID, name: str) -> None:
        call = self._get(call_id)
        async with call.lock:
            await self._ensure_bridge(call)
            await self._request("POST", f"/bridges/{call.bridge}/record", name=name, format="wav", ifExists="fail")

    async def read_recording(self, name: str) -> AsyncIterator[bytes]:  # type: ignore[override]
        async with self._http.stream("GET", f"/recordings/stored/{name}/file") as response:
            if response.status_code != 200:
                raise TelephonyError("The recording is not available.")
            async for chunk in response.aiter_bytes():
                yield chunk

    async def delete_recording(self, name: str) -> None:
        await self._request("DELETE", f"/recordings/stored/{name}", missing_ok=True)
