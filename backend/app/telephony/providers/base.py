"""What the application needs from a telephone system.

Calls are always identified by *our* call id; a provider keeps the mapping to
its own ids. Providers report what really happened through events and never
guess: `TransferAnswered` means the provider confirmed that a person picked up."""

from __future__ import annotations

import enum
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

from app.core.exceptions import AppError
from app.telephony.media import MediaStream


class TelephonyError(AppError):
    status_code = 502
    code = "telephony_error"


class TelephonyUnavailableError(TelephonyError):
    status_code = 503
    code = "telephony_unavailable"


class NotSupportedError(TelephonyError):
    status_code = 501
    code = "not_supported_by_provider"


class Outcome(str, enum.Enum):
    """How a call ended, as reported by the network."""

    COMPLETED = "completed"  # it had been answered
    BUSY = "busy"
    REJECTED = "rejected"
    NO_ANSWER = "no_answer"
    CANCELED = "canceled"
    FAILED = "failed"


@dataclass(frozen=True)
class CallEvent:
    call_id: uuid.UUID


@dataclass(frozen=True)
class CallIncoming(CallEvent):
    from_number: str
    to_number: str
    provider_call_id: str


@dataclass(frozen=True)
class CallRinging(CallEvent):
    pass


@dataclass(frozen=True)
class CallAnswered(CallEvent):
    pass


@dataclass(frozen=True)
class CallEnded(CallEvent):
    outcome: Outcome
    reason: str | None = None


@dataclass(frozen=True)
class TransferAnswered(CallEvent):
    pass


@dataclass(frozen=True)
class TransferFailed(CallEvent):
    reason: str


EventHandler = Callable[[CallEvent], Awaitable[None]]


@dataclass(frozen=True)
class Capabilities:
    hold: bool = False
    transfer: bool = False
    recording: bool = False


@dataclass(frozen=True)
class ProviderStatus:
    connected: bool
    detail: str | None = None
    can_dial_numbers: bool = False  # real phone numbers, not only internal extensions


class TelephonyProvider(ABC):
    name: str
    capabilities: Capabilities

    @abstractmethod
    async def start(self, on_event: EventHandler) -> None:
        """Connect (and keep reconnecting) in the background; must not raise when the system is down."""

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    async def status(self) -> ProviderStatus: ...

    @abstractmethod
    async def dial(self, call_id: uuid.UUID, target: str, *, caller_id: str, ring_timeout_s: int) -> str:
        """Start calling; returns the provider's id. The result arrives as events."""

    @abstractmethod
    async def answer(self, call_id: uuid.UUID) -> None: ...

    @abstractmethod
    async def reject(self, call_id: uuid.UUID) -> None: ...

    @abstractmethod
    async def hangup(self, call_id: uuid.UUID) -> None:
        """End the call; does nothing when it is already over."""

    def release(self, call_id: uuid.UUID) -> None:  # noqa: B027 - optional
        """Forget a call the application considers over."""

    @abstractmethod
    async def open_media(self, call_id: uuid.UUID) -> MediaStream:
        """Connect the audio of an answered call to us (again, after a hold or a failed transfer).

        The provider owns the stream and closes it when the call moves on."""

    async def hold(self, call_id: uuid.UUID) -> None:
        raise NotSupportedError(f"{self.name} cannot put this call on hold.")

    async def resume(self, call_id: uuid.UUID) -> None:
        raise NotSupportedError(f"{self.name} cannot put this call on hold.")

    async def transfer(self, call_id: uuid.UUID, target: str, *, caller_id: str, timeout_s: int) -> None:
        """Ring `target` and connect it to the customer. Ends in TransferAnswered or TransferFailed."""
        raise NotSupportedError(f"{self.name} cannot transfer this call.")

    async def target_available(self, target: str) -> bool | None:
        """Whether `target` can ring at all right now: False when it is known to be unreachable
        (e.g. a desk phone that is not logged in), None when the provider cannot tell."""
        return None

    async def start_recording(self, call_id: uuid.UUID, name: str) -> None:
        raise NotSupportedError(f"{self.name} recording is not available.")

    def read_recording(self, name: str) -> AsyncIterator[bytes]:
        raise NotSupportedError(f"{self.name} recording is not available.")

    async def delete_recording(self, name: str) -> None:
        raise NotSupportedError(f"{self.name} recording is not available.")
