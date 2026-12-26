"""A simulated telephone system: no network, nobody is called."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import numpy as np

from app.telephony.media import MediaClosedError, MediaStream
from app.telephony.providers.base import (
    CallEnded,
    Capabilities,
    EventHandler,
    Outcome,
    ProviderStatus,
    TelephonyError,
    TelephonyProvider,
)


class FakeMedia(MediaStream):
    def __init__(self, *, auto_play: bool = True) -> None:
        super().__init__()
        self.auto_play = auto_play  # False: speech starts but never finishes by itself
        self.incoming: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.played: list[tuple[str, float]] = []  # (mark, seconds)
        self.cleared = 0
        self.closed = False

    async def hear(self, pcm: bytes) -> None:
        """The customer says something (16 kHz PCM), in 20 ms packets."""
        for i in range(0, len(pcm), 640):
            self.incoming.put_nowait(pcm[i : i + 640])

    async def frames(self) -> AsyncIterator[bytes]:
        while (pcm := await self.incoming.get()) is not None:
            yield pcm

    async def play(self, samples: np.ndarray, sample_rate: int, *, start: str, end: str) -> None:
        if self.closed:
            raise MediaClosedError
        self.played.append((start, len(samples) / sample_rate))
        self.on_mark(start)
        if self.auto_play:
            await asyncio.sleep(0.01)
            self.on_mark(end)

    async def clear(self) -> None:
        self.cleared += 1

    async def close(self) -> None:
        self.closed = True
        self.incoming.put_nowait(None)


class FakeTelephony(TelephonyProvider):
    name = "fake"

    def __init__(self, *, capabilities: Capabilities | None = None) -> None:
        self.capabilities = capabilities or Capabilities(hold=True, transfer=True, recording=True)
        self.emit: EventHandler = None  # type: ignore[assignment]
        self.connected = True
        self.dialed: list[tuple[str, str]] = []
        self.dial_error: TelephonyError | None = None
        self.transfer_error: TelephonyError | None = None
        # Hand-off phones known to be reachable (True) or not (False); missing = cannot tell.
        self.reachable: dict[str, bool] = {}
        self.media_error: TelephonyError | None = None
        self.auto_play = True
        self.silent_hangup = False  # the provider never confirms the end
        self.media: dict[uuid.UUID, list[FakeMedia]] = {}
        self.log: list[tuple[Any, ...]] = []
        self.recordings: dict[str, bytes] = {}

    async def start(self, on_event: EventHandler) -> None:
        self.emit = on_event

    async def stop(self) -> None: ...

    async def status(self) -> ProviderStatus:
        detail = None if self.connected else "not reachable"
        return ProviderStatus(self.connected, detail, can_dial_numbers=self.connected)

    async def dial(self, call_id: uuid.UUID, target: str, *, caller_id: str, ring_timeout_s: int) -> str:
        if self.dial_error:
            raise self.dial_error
        self.dialed.append((target, caller_id))
        return f"fake-{call_id}"

    async def answer(self, call_id: uuid.UUID) -> None:
        self.log.append(("answer", call_id))

    async def reject(self, call_id: uuid.UUID) -> None:
        self.log.append(("reject", call_id))

    async def hangup(self, call_id: uuid.UUID) -> None:
        self.log.append(("hangup", call_id))
        if not self.silent_hangup:
            asyncio.get_running_loop().create_task(self.emit(CallEnded(call_id, Outcome.COMPLETED)))

    async def open_media(self, call_id: uuid.UUID) -> MediaStream:
        if self.media_error:
            raise self.media_error
        media = FakeMedia(auto_play=self.auto_play)
        self.media.setdefault(call_id, []).append(media)
        return media

    async def hold(self, call_id: uuid.UUID) -> None:
        self.log.append(("hold", call_id))

    async def resume(self, call_id: uuid.UUID) -> None:
        self.log.append(("resume", call_id))

    async def transfer(self, call_id: uuid.UUID, target: str, *, caller_id: str, timeout_s: int) -> None:
        if self.transfer_error:
            raise self.transfer_error
        self.log.append(("transfer", call_id, target))

    async def target_available(self, target: str) -> bool | None:
        return self.reachable.get(target)

    async def start_recording(self, call_id: uuid.UUID, name: str) -> None:
        self.recordings[name] = b"RIFFfake"

    async def read_recording(self, name: str) -> AsyncIterator[bytes]:  # type: ignore[override]
        if name not in self.recordings:
            raise TelephonyError("The recording is not available.")
        yield self.recordings[name]

    async def delete_recording(self, name: str) -> None:
        self.recordings.pop(name, None)
