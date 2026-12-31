"""The life of a phone call: permission → dial/answer → AI conversation →
(hold, transfer) → history.

Provider events for one call are handled one at a time, in order. Everything
that takes long (the conversation itself, ringing a colleague) runs outside
that lock, so a hang-up is always noticed immediately.

State lives in this process: run one backend process per telephony provider."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.ai.services import ConversationService
from app.core.config import _REPO_ROOT, Settings
from app.core.exceptions import AppError, ConflictError
from app.core.hours import is_open
from app.core.logging import get_logger
from app.crm.sync import CrmSync
from app.models import Call, CallDirection, CallStatus, ConversationChannel, HandoffStatus, ResponseMode
from app.realtime.adapters import ConversationBrain, STTTranscriber, TTSSpeaker
from app.realtime.engine import VoiceSession
from app.realtime.ports import SpokenAudio
from app.realtime.runtime import RealtimeRuntime
from app.realtime.schemas import ComponentStatus
from app.stt.service import STTService
from app.stt.speaker import SpeakerLock, SpeakerModel
from app.sales.insights import NothingToAnalyzeError, analyze
from app.sales.language import Language
from app.sales.store import AssessmentNotFoundError
from app.telephony.numbers import callable_number, dial_target, normalize, split_list
from app.telephony.providers.base import (
    CallAnswered,
    CallEnded,
    CallEvent,
    CallIncoming,
    CallRinging,
    NotSupportedError,
    Outcome,
    TelephonyError,
    TelephonyProvider,
    TelephonyUnavailableError,
    TransferAnswered,
    TransferFailed,
)
from app.telephony.schemas import OutboundCallRequest
from app.telephony.opening import (
    CallerProfile,
    CallOpening,
    OpeningTexts,
    load_profile,
    note_wrong_person,
    profile_context,
)
from app.telephony import roman_urdu
from app.telephony.session import ROMAN_URDU_REPLIES, CallBrain, CallSession, ControlReplies, PhraseSpeaker
from app.telephony.store import CallStore, DuplicateCallError
from app.tts.service import TTSService

logger = get_logger("app.telephony")

_TRANSFER_FAILED_LINE = (
    "I'm sorry, no colleague could answer just now. I've noted your request, so a colleague can call you back. "
    "Is there anything I can help you with meanwhile?"
)
_RESUMED_LINE = "Thank you for holding. How can I help you?"
_PREPARE_TIMEOUT_S = 60.0
_INBOUND_PREPARE_TIMEOUT_S = 8.0  # the caller hears ringing meanwhile
_END_GRACE_S = 3.0  # the provider's own "call ended" normally arrives right after the audio stops


class CallNotPermittedError(AppError):
    status_code = 403
    code = "call_not_permitted"


class TooManyCallsError(AppError):
    status_code = 429
    code = "too_many_calls"


class CallStateError(ConflictError):
    code = "invalid_call_state"


class EngineNotReadyError(AppError):
    status_code = 503
    code = "voice_engine_unavailable"


@dataclass
class Engine:
    """The existing services a call needs (looked up per call, so tests can replace them)."""

    conversations: ConversationService
    stt: STTService
    tts: TTSService
    realtime: RealtimeRuntime
    components: Callable[[], Awaitable[dict[str, ComponentStatus]]]
    tts_urdu: TTSService | None = None  # Kokoro, for calls in Roman Urdu


@dataclass
class ActiveCall:
    id: uuid.UUID
    direction: CallDirection
    number: str
    purpose: str | None = None
    voice: str | None = None
    record: bool = False
    campaign: dict[str, Any] | None = None  # purpose, audience and sales strategy of its campaign
    profile: CallerProfile | None = None  # what the CRM knows about the customer (outbound)
    opening: CallOpening | None = None  # the fixed start of an outbound call
    language: Language = Language.ENGLISH  # the language the call starts in (AI_CALL_LANGUAGE)
    brain: CallBrain | None = None  # follows the customer's language during the call
    status: CallStatus = CallStatus.QUEUED
    conversation_id: uuid.UUID | None = None
    answered_at: float | None = None
    handoff: HandoffStatus = HandoffStatus.NONE
    result: str | None = None
    ended: bool = False
    session: CallSession | None = None
    session_task: asyncio.Task[None] | None = None
    timer: asyncio.Task[None] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    done: asyncio.Event = field(default_factory=asyncio.Event)


class CallService:
    def __init__(
        self, *, settings: Settings, provider: TelephonyProvider, store: CallStore, engine: Callable[[], Engine],
        crm: CrmSync | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC), end_grace_s: float = _END_GRACE_S,
    ) -> None:
        self.settings = settings
        self.provider = provider
        self.store = store
        self._engine = engine
        self._crm = crm
        self._now = now
        self._end_grace_s = end_grace_s
        self.calls: dict[uuid.UUID, ActiveCall] = {}
        self._place_lock = asyncio.Lock()
        self._speaker_model: SpeakerModel | None = None  # loaded for the first call that needs it
        self._tasks: set[asyncio.Task[Any]] = set()
        self._phrases: dict[str, OrderedDict[str, SpokenAudio]] = {}
        self._fixed: set[str] = set()
        self._stopping = False

    # --- lifecycle --------------------------------------------------------------------------

    async def start(self) -> None:
        try:
            closed = await self.store.close_abandoned(self.provider.name)
            if closed:
                logger.warning("Closed calls left over from an earlier run", extra={"count": closed})
        except Exception:  # noqa: BLE001 - the database may come up later
            logger.exception("Could not check for abandoned calls")
        await self.provider.start(self.on_event)
        self._spawn(self._warm_phrases())
        self._spawn(self._purge_recordings())

    async def stop(self) -> None:
        self._stopping = True
        for call in list(self.calls.values()):
            call.result = call.result or "server_shutdown"
            try:
                await self.hangup(call.id)
                await asyncio.wait_for(call.done.wait(), timeout=2)
            except (TimeoutError, AppError):
                await self._finalize(call, Outcome.COMPLETED if call.answered_at else Outcome.CANCELED, "server_shutdown")
        # Only tasks of this event loop can be awaited here (tests may run the app on several).
        loop = asyncio.get_running_loop()
        mine = [task for task in self._tasks if task.get_loop() is loop]
        for task in mine:
            task.cancel()
        await asyncio.gather(*mine, return_exceptions=True)
        await self.provider.stop()

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("A telephony task failed", exc_info=exc)

    def _speaker_lock(self) -> SpeakerLock | None:
        """This call's lock on its customer's voice (TELEPHONY_SPEAKER_LOCK), or None."""
        s = self.settings
        if s.telephony_speaker_lock == "off":
            return None
        if self._speaker_model is None:
            path = Path(s.speaker_model_path)
            self._speaker_model = SpeakerModel(path if path.is_absolute() else _REPO_ROOT / path)
        if not self._speaker_model.available():
            logger.warning("Speaker lock is on but the model is missing", extra={"path": str(self._speaker_model.model_path)})
            return None
        return SpeakerLock(self._speaker_model, threshold=s.speaker_lock_threshold)

    # --- spoken texts -------------------------------------------------------------------------

    def _text(self, template: str, language: Language = Language.ENGLISH) -> str:
        s = self.settings
        name = s.ai_assistant_name.strip()
        if language is not Language.ENGLISH:
            name = s.ai_assistant_name_urdu.strip() or name  # "Ali" when he speaks Urdu
        return template.replace("{company}", s.ai_company_name.strip() or "our company").replace(
            "{assistant}", name or "the assistant"
        )

    def greeting(self, direction: CallDirection, *, recorded: bool = False, language: Language = Language.ENGLISH) -> str:
        s = self.settings
        if language is not Language.ENGLISH:
            return self._text(roman_urdu.GREETING, language) + (roman_urdu.RECORDED if recorded else "")
        template = s.telephony_outbound_greeting if direction is CallDirection.OUTBOUND else s.telephony_inbound_greeting
        return self._text(template) + (" This call is recorded." if recorded else "")

    def _speaker(self, voice: str | None, language_for: Callable[[], str] | None = None) -> PhraseSpeaker:
        """`language_for`: the call's language now; Roman Urdu is spoken by the Urdu voice."""
        key = (voice or self.settings.tts_default_voice).lower()
        engine = self._engine()
        speaker = TTSSpeaker(
            engine.tts, voice=voice, speed=None, available=True,
            urdu=engine.tts_urdu, language_for=language_for,
            urdu_voice=self.settings.tts_urdu_voice or (engine.tts_urdu.voices()[0].id if engine.tts_urdu else None),
        )
        return PhraseSpeaker(speaker, self._phrases.setdefault(key, OrderedDict()), self._fixed)

    def _filler_texts(self) -> list[str]:
        more = [t.strip() for t in self.settings.telephony_filler_more.split("|") if t.strip()]
        return list(dict.fromkeys([self.settings.telephony_filler_text, *more]))

    async def _warm_phrases(self) -> None:
        """Generate the sentences that never change, so calls do not wait for them."""
        if not (await self._engine().tts.status()).ready:
            return
        s, replies = self.settings, ControlReplies()
        phrases = [self.greeting(CallDirection.OUTBOUND), self.greeting(CallDirection.INBOUND)]
        phrases += [*self._filler_texts(), s.telephony_silence_goodbye, s.telephony_unclear_again_text]
        phrases += [replies.connecting, replies.nobody, replies.unavailable, replies.opted_out]
        phrases += [_TRANSFER_FAILED_LINE, _RESUMED_LINE, s.conv_reprompt_text, s.conv_error_text, s.conv_ai_error_text]
        if s.telephony_business_hours:
            phrases.append(self._text(s.telephony_closed_message))
        # Roman Urdu, in its own voice: any call can switch to it, and fillers are only played once ready.
        u = ROMAN_URDU_REPLIES
        urdu = [*roman_urdu.FILLERS, *roman_urdu.ENGINE_TEXTS.values(), u.connecting, u.nobody, u.unavailable, u.opted_out]
        urdu += [roman_urdu.TRANSFER_FAILED_LINE, roman_urdu.RESUMED_LINE]
        if s.ai_call_language != "en":
            urdu.append(self.greeting(CallDirection.OUTBOUND, language=Language(s.ai_call_language)))
        speaker, speaker_ur = self._speaker(None), self._speaker(None, lambda: Language.ROMAN_URDU.value)
        for spoken_by, phrase in [*((speaker, p) for p in phrases), *((speaker_ur, p) for p in urdu)]:
            try:
                await spoken_by.prepare(phrase)
            except AppError as exc:
                logger.warning("Could not prepare a phrase: %s", exc.message)
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not prepare a phrase: %s", type(exc).__name__)
                return
        logger.info("Call phrases are ready")

    def _warm_model(self) -> None:
        """While the phone rings: Ollama drops an idle model, and loading it takes ~8 s."""
        if self.settings.ai_preload_model:
            self._spawn(self._engine().conversations.llm.preload())

    # --- permission -----------------------------------------------------------------------------

    def _local_now(self) -> datetime:
        return self._now().astimezone(ZoneInfo(self.settings.telephony_timezone))

    def open_now(self) -> bool:
        return is_open(self.settings.telephony_business_hours, self._local_now())

    def outbound_allowed_now(self) -> bool:
        return is_open(self.settings.telephony_outbound_hours, self._local_now())

    @property
    def handoff_targets(self) -> list[str]:
        if not self.provider.capabilities.transfer:
            return []
        return [dial_target(t, self.settings) for t in split_list(self.settings.telephony_handoff_targets)]

    def _sessions_in_use(self) -> int:
        browser = set(self._engine().realtime.sessions) - set(self.calls)
        return len(browser) + sum(1 for c in self.calls.values() if c.status is not CallStatus.TRANSFERRED)

    async def _require_engine(self) -> None:
        parts = await self._engine().components()
        missing = [name for name in ("vad", "stt", "ai", "tts") if not parts[name].ready]
        if missing:
            raise EngineNotReadyError(f"Phone calls need: {', '.join(missing)}.", details={"missing": missing})

    # --- outbound -----------------------------------------------------------------------------------

    async def place_call(self, req: OutboundCallRequest, *, idempotency_key: str | None = None) -> tuple[Call, bool]:
        """Returns the call, and False if this key had already created it."""
        s = self.settings
        number = callable_number(req.phone_number, s)
        if not s.ai_company_name.strip():
            raise CallNotPermittedError("Set AI_COMPANY_NAME first: customers must be told who is calling.")
        if req.voice:
            self._engine().tts.resolve_voice(req.voice, None)
        campaign = None
        if req.campaign_id is not None:
            from app.campaigns.service import for_call

            campaign = await asyncio.to_thread(for_call, None, req.campaign_id)
            if campaign["status"] != "active":
                raise CallNotPermittedError(f"The campaign is {campaign['status']}: only an active campaign can be called.")
        purpose = req.purpose or (campaign or {}).get("purpose")
        async with self._place_lock:
            if idempotency_key and (earlier := await self.store.by_idempotency_key(idempotency_key)):
                if earlier.phone_number != number:
                    raise ConflictError("This Idempotency-Key was already used for another number.")
                return earlier, False
            if await self.store.is_blocked(number):
                raise CallNotPermittedError("This number is on the do-not-call list.")
            sales = self._engine().conversations.sales
            if sales is not None and not await sales.may_call(number, req.consent.obtained_at):
                raise CallNotPermittedError(
                    "This customer declined our offer. Call again only with a consent given after that (consent.obtained_at)."
                )
            if not self.outbound_allowed_now():
                raise CallNotPermittedError(
                    f"Outside the permitted calling hours ({s.telephony_outbound_hours}, {s.telephony_timezone})."
                )
            _, active = await self.store.list(
                phone_number=number, direction=CallDirection.OUTBOUND, active=True, limit=1
            )
            if active:
                raise DuplicateCallError("There is already a call to this number in progress.")
            if await self.store.outbound_since(timedelta(minutes=1)) >= s.telephony_calls_per_minute:
                raise TooManyCallsError("Too many calls were started in the last minute.")
            if await self.store.outbound_since(timedelta(days=1), number) >= s.telephony_max_attempts_per_day:
                raise TooManyCallsError("This number was already called as often as is allowed in 24 hours.")
            if self._sessions_in_use() >= s.conv_max_sessions:
                raise TooManyCallsError("The voice engine is busy with other conversations.")
            await self._require_engine()
            row = await self.store.create(
                id=uuid.uuid4(), provider=self.provider.name, direction=CallDirection.OUTBOUND, phone_number=number,
                our_number=s.telephony_caller_id or None, status=CallStatus.QUEUED, purpose=purpose,
                lead_id=req.lead_id, campaign_id=req.campaign_id, authorized_by=req.authorized_by, consent=req.consent.model_dump(mode="json"),
                idempotency_key=idempotency_key,
            )
            record = (
                s.telephony_recording_enabled and self.provider.capabilities.recording and req.consent.recording
            )
            call = ActiveCall(
                row.id, CallDirection.OUTBOUND, number, purpose=purpose, voice=req.voice, record=record, campaign=campaign,
                language=Language(s.ai_call_language),
            )
            if req.lead_id is not None:
                # A call to a lead (from the CRM or a campaign): the personal opening, and what we know of them.
                # A number dialled by hand keeps the general greeting.
                call.profile = await asyncio.to_thread(load_profile, lead_id=req.lead_id)
                if call.profile.lead_id is not None:
                    call.opening = CallOpening(
                        call.profile, OpeningTexts.from_settings(s), purpose=purpose, recorded=record, language=call.language
                    )
            self.calls[call.id] = call
        logger.info("Outbound call created", extra={"call_id": str(call.id)})
        self._warm_model()
        self._spawn(self._dial(call))
        return row, True

    async def _dial(self, call: ActiveCall) -> None:
        s = self.settings
        try:
            # The greeting must be ready before anyone picks up.
            greeting = call.opening.first_line() if call.opening else self.greeting(call.direction, recorded=call.record, language=call.language)
            spoken_by = self._speaker(call.voice, lambda: call.language.value)
            await asyncio.wait_for(spoken_by.prepare(greeting), timeout=_PREPARE_TIMEOUT_S)
            async with call.lock:
                if call.ended:
                    return
                await self._set(call, CallStatus.DIALING)
                provider_id = await self.provider.dial(
                    call.id, call.number, caller_id=s.telephony_caller_id, ring_timeout_s=s.telephony_ring_timeout_s
                )
                await self.store.update(call.id, provider_call_id=provider_id)
        except Exception as exc:  # noqa: BLE001
            reason = exc.message if isinstance(exc, AppError) else f"Could not start the call ({type(exc).__name__})"
            logger.warning("Outbound call failed to start: %s", reason, extra={"call_id": str(call.id)})
            await self._finalize(call, Outcome.FAILED, reason)

    # --- events ----------------------------------------------------------------------------------------

    async def on_event(self, event: CallEvent) -> None:
        if isinstance(event, CallIncoming):
            return await self._on_incoming(event)
        call = self.calls.get(event.call_id)
        if call is None:
            return
        async with call.lock:
            if call.ended:
                return
            if isinstance(event, CallRinging):
                if call.status is CallStatus.DIALING:
                    await self._set(call, CallStatus.RINGING)
            elif isinstance(event, CallAnswered):
                await self._on_answered(call)
            elif isinstance(event, TransferAnswered):
                call.handoff, call.result = HandoffStatus.COMPLETED, "transferred"
                await self._set(call, CallStatus.TRANSFERRED, handoff_status=HandoffStatus.COMPLETED)
            elif isinstance(event, TransferFailed):
                if call.status is CallStatus.TRANSFERRING:
                    call.handoff = HandoffStatus.FAILED
                    await self._set(
                        call, CallStatus.IN_PROGRESS,
                        handoff_status=HandoffStatus.FAILED, handoff_reason=event.reason[:300],
                    )
                    self._talk(call, self._in_language(call, _TRANSFER_FAILED_LINE, roman_urdu.TRANSFER_FAILED_LINE))
        if isinstance(event, CallEnded):
            await self._finalize(call, event.outcome, event.reason)

    async def _on_incoming(self, event: CallIncoming) -> None:
        s = self.settings
        number = normalize(event.from_number, s)
        call = ActiveCall(event.call_id, CallDirection.INBOUND, number, status=CallStatus.RINGING)
        busy = self._stopping or self._sessions_in_use() >= s.conv_max_sessions
        self.calls[call.id] = call
        if not busy:
            self._warm_model()
        try:
            async with call.lock:
                await self.store.create(
                    id=call.id, provider=self.provider.name, provider_call_id=event.provider_call_id,
                    direction=CallDirection.INBOUND, phone_number=number, our_number=event.to_number[:40] or None,
                    status=CallStatus.RINGING,
                )
                if not busy:
                    try:
                        await self._require_engine()
                    except EngineNotReadyError as exc:
                        logger.error("Incoming call refused: %s", exc.message)
                        busy = True
            if busy:
                call.result = "not_accepted"
                await self.provider.reject(call.id)
                return await self._finalize(
                    call, Outcome.FAILED, "The call was not accepted: the AI agent is busy or not ready"
                )
            opened = self.open_now()
            text = self.greeting(call.direction) if opened else self._text(s.telephony_closed_message)
            try:
                await asyncio.wait_for(self._speaker(None).prepare(text), timeout=_INBOUND_PREPARE_TIMEOUT_S)
            except TimeoutError:
                pass  # answered anyway; the greeting follows as soon as it is generated
            async with call.lock:
                if call.ended:
                    return  # the caller gave up while it was ringing
                await self.provider.answer(call.id)
                if not opened:
                    call.result = "after_hours"
                await self._on_answered(call, opening=text, end_after=not opened)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Could not take an incoming call")
            try:
                await self.provider.reject(call.id)
            except AppError:
                pass
            await self._finalize(call, Outcome.FAILED, f"Could not answer ({type(exc).__name__})")

    async def _on_answered(self, call: ActiveCall, *, opening: str | None = None, end_after: bool = False) -> None:
        if call.answered_at is not None:
            return
        call.answered_at = time.monotonic()
        conversation = await self._engine().conversations.store.create(
            mode=ResponseMode.PHONE, channel=ConversationChannel.PHONE, external_ref=str(call.id)
        )
        call.conversation_id = conversation.id
        await self._set(call, CallStatus.IN_PROGRESS, answered_at=datetime.now(UTC), conversation_id=conversation.id)
        call.timer = self._spawn(self._limit_duration(call))
        first_line = call.opening.first_line() if call.opening else self.greeting(call.direction, recorded=call.record, language=call.language)
        self._talk(call, opening or first_line, end_after=end_after, first=True)

    async def _limit_duration(self, call: ActiveCall) -> None:
        await asyncio.sleep(self.settings.telephony_max_call_minutes * 60)
        call.result = call.result or "max_duration"
        await self.provider.hangup(call.id)

    # --- the AI conversation ----------------------------------------------------------------------------

    def _talk(self, call: ActiveCall, opening: str, *, end_after: bool = False, first: bool = False) -> None:
        call.session_task = self._spawn(self._converse(call, opening, end_after, first))

    async def _converse(self, call: ActiveCall, opening: str, end_after: bool, first: bool) -> None:
        engine = self._engine()
        try:
            stream = await self.provider.open_media(call.id)
            if first and call.record:
                await self._start_recording(call)
            assert engine.realtime.detector_factory is not None
            brain = CallBrain(
                ConversationBrain(
                    engine.conversations, channel=ConversationChannel.PHONE, call_context=self._context(call)
                ),
                engine.conversations.store,
                can_transfer=bool(self.handoff_targets),
                on_opt_out=lambda: self._opt_out(call),
                on_human_unavailable=lambda: self._note_handoff_request(call),
                transfer_available=self.handoff_available,
                on_transfer_unavailable=lambda: self._note_handoff_request(
                    call, "The customer asked for a person, but no colleague's phone was reachable"
                ),
                opening=call.opening,
                on_wrong_person=lambda: self._wrong_person(call),
                language=call.brain.language if call.brain is not None else call.language,
            )
            call.brain = brain
            speaker = self._speaker(
                call.voice, lambda: (call.brain.language if call.brain is not None else call.language).value
            )
            voice = VoiceSession(
                config=replace(
                    engine.realtime.engine_config,
                    stream_speech=True,
                    stream_reply=True,
                    reply_gather_ms=self.settings.telephony_reply_gather_ms,
                    silence_timeout_s=self.settings.telephony_silence_timeout_s,
                    silence_goodbye_text=self.settings.telephony_silence_goodbye,
                    unclear_again_text=self.settings.telephony_unclear_again_text,
                    texts_by_language={Language.ROMAN_URDU.value: roman_urdu.ENGINE_TEXTS},
                    endpoint=replace(
                        engine.realtime.engine_config.endpoint,
                        end_silence_ms=self.settings.telephony_end_silence_ms,
                        strict_threshold=self.settings.telephony_barge_in_threshold,
                        strict_min_speech_ms=self.settings.telephony_barge_in_min_ms,
                    ),
                ),
                detector=engine.realtime.detector_factory(),
                # A call in Roman Urdu may listen in another language (TELEPHONY_STT_LANGUAGE_URDU).
                transcriber=STTTranscriber(engine.stt, language_for=lambda: (
                    self.settings.telephony_stt_language_urdu or None
                ) if brain.language is not Language.ENGLISH else None,
                    speaker_lock=self._speaker_lock(), other_speaker=self.settings.telephony_speaker_lock),
                brain=brain,
                speaker=speaker,
                events=engine.realtime.events,
                conversation_id=call.conversation_id,
                session_id=call.id,
            )
            voice.use_language(brain.language.value)  # a call that starts in Roman Urdu re-prompts in it too
            filler_ms = self.settings.telephony_filler_after_ms
            fillers = [speaker.cached(t) for t in self._filler_texts()] if filler_ms else []
            fillers_ur = [
                f for t in roman_urdu.FILLERS if filler_ms and (f := speaker.cached(t, Language.ROMAN_URDU.value)) is not None
            ]
            session = CallSession(
                voice, stream, brain=brain,
                filler=next((f for f in fillers if f is not None), None),
                fillers=[f for f in fillers if f is not None],
                fillers_by_language={Language.ROMAN_URDU.value: fillers_ur},
                filler_after_s=filler_ms / 1000,
            )
        except Exception as exc:  # noqa: BLE001
            if not call.ended:
                logger.exception("Could not connect the call to the AI", extra={"call_id": str(call.id)})
                call.result = "audio_failed"
                await self._hang_up_and_close(call, f"The call's audio could not be connected ({type(exc).__name__})")
            return
        if call.ended:
            return await stream.close()
        call.session = session
        engine.realtime.sessions[call.id] = voice
        try:
            reason = await session.run(opening, end_after=end_after)
        finally:
            engine.realtime.sessions.pop(call.id, None)
            if call.session is session:
                call.session = None
        logger.info("AI conversation ended", extra={"call_id": str(call.id), "reason": reason})
        if call.ended or reason in ("hold", "transfer", "call_ended"):
            return
        if reason == "handoff_requested":
            try:
                await self.transfer(call.id, None, stopped=True)
            except AppError as exc:
                logger.warning("The hand-off could not be started: %s", exc.message)
                await self.on_event(TransferFailed(call.id, exc.message))
            return
        if reason in ("opted_out", "customer_silent", "wrong_person", "goodbye"):
            call.result = reason
        elif reason == "audio_disconnected":
            # Normally the customer hung up, and the provider says so in a moment.
            try:
                await asyncio.wait_for(call.done.wait(), timeout=self._end_grace_s)
                return
            except TimeoutError:
                pass
        await self._hang_up_and_close(call, None)

    async def _hang_up_and_close(self, call: ActiveCall, reason: str | None) -> None:
        try:
            await self.provider.hangup(call.id)
            await asyncio.wait_for(call.done.wait(), timeout=self._end_grace_s)
        except (TimeoutError, TelephonyError) as exc:
            # The provider did not report the end itself.
            if isinstance(exc, TelephonyUnavailableError):
                reason = "provider_disconnected"
            await self._finalize(call, Outcome.COMPLETED, reason)
            self.provider.release(call.id)

    @staticmethod
    def _in_language(call: ActiveCall, english: str, urdu: str) -> str:
        language = call.brain.language if call.brain is not None else call.language
        return english if language is Language.ENGLISH else urdu

    def _context(self, call: ActiveCall) -> str:
        lines = [
            "- You called the customer." if call.direction is CallDirection.OUTBOUND else "- The customer called us.",
            "- They have already been greeted and told that you are an AI. Do not greet them again.",
        ]
        lines += profile_context(getattr(call, "profile", None), getattr(call, "opening", None))
        if call.purpose:
            lines.append(f"- Reason for the call: {call.purpose.rstrip('. ')}. If they ask why you are calling, say this plainly.")
        elif call.direction is CallDirection.OUTBOUND:
            lines.append("- If they ask why you are calling, say plainly that it is to tell them about our products.")
        if call.campaign:
            if call.campaign.get("audience"):
                lines.append(f"- This call is for customers like: {call.campaign['audience'][:300]}.")
            lines.append(f"- Campaign sales strategy: {call.campaign['strategy_id']}")
        if self.handoff_targets:
            lines.append("- A human colleague can take over, but only offer it if the customer asks for a person or is "
                         "clearly upset with you, and at most once in the call. Otherwise keep helping them yourself.")
        if call.handoff is HandoffStatus.FAILED:
            lines.append("- No colleague could answer just now. Do not offer it again.")
        if call.language is not Language.ENGLISH:
            lines.append(f"- Call language: {call.language.value}")
        return "\n".join(lines)

    async def _wrong_person(self, call: ActiveCall) -> None:
        call.result = "wrong_person"
        if call.profile is not None and call.profile.lead_id is not None:
            await asyncio.to_thread(note_wrong_person, call.profile.lead_id)

    async def _opt_out(self, call: ActiveCall) -> None:
        await self.store.block(call.number, source="customer_request", reason="Asked during a call", call_id=call.id)

    async def _note_handoff_request(
        self, call: ActiveCall, reason: str = "The customer asked for a person, but no hand-off target is configured"
    ) -> None:
        call.handoff = HandoffStatus.FAILED
        await self.store.update(call.id, handoff_status=HandoffStatus.FAILED, handoff_reason=reason[:300])

    async def _first_reachable(self, targets: list[str]) -> str | None:
        """The first hand-off phone that is not known to be offline (else the first one, whose
        failure the customer then hears about)."""
        for target in targets:
            try:
                if await asyncio.wait_for(self.provider.target_available(target), timeout=2) is not False:
                    return target
            except Exception:  # noqa: BLE001
                return target
        return targets[0] if targets else None

    async def handoff_available(self) -> bool:
        """Whether one of the hand-off phones can ring now. Unknown counts as available: the
        transfer itself then confirms or fails, and the customer hears which."""
        targets = self.handoff_targets
        if not targets:
            return False
        for target in targets:
            try:
                state = await asyncio.wait_for(self.provider.target_available(target), timeout=2)
            except Exception as exc:  # noqa: BLE001 - a check must never break the call
                logger.warning("Hand-off check failed for %s: %s", target, type(exc).__name__)
                state = None
            if state is not False:
                return True
        logger.info("No hand-off phone is reachable", extra={"targets": targets})
        return False

    # --- commands --------------------------------------------------------------------------------------------

    def _active(self, call_id: uuid.UUID) -> ActiveCall:
        call = self.calls.get(call_id)
        if call is None or call.ended:
            raise CallStateError("This call is not active.")
        return call

    async def hangup(self, call_id: uuid.UUID) -> None:
        call = self._active(call_id)
        call.result = call.result or "ended_by_us"
        if call.status is CallStatus.QUEUED:
            return await self._finalize(call, Outcome.CANCELED, None)
        await self.provider.hangup(call.id)

    async def _stop_session(self, call: ActiveCall, reason: str) -> None:
        session, task = call.session, call.session_task
        if session is not None:
            await session.stop(reason)
        if task is not None and task is not asyncio.current_task():
            await asyncio.wait({task}, timeout=5)

    async def hold(self, call_id: uuid.UUID) -> None:
        call = self._active(call_id)
        if not self.provider.capabilities.hold:
            raise NotSupportedError(f"{self.provider.name} cannot put this call on hold.")
        async with call.lock:
            if call.status is not CallStatus.IN_PROGRESS or call.session is None:
                raise CallStateError("Only a call that is talking to the AI can be put on hold.")
            await self._stop_session(call, "hold")
            await self.provider.hold(call.id)
            await self._set(call, CallStatus.ON_HOLD)

    async def resume(self, call_id: uuid.UUID) -> None:
        call = self._active(call_id)
        async with call.lock:
            if call.status is not CallStatus.ON_HOLD:
                raise CallStateError("This call is not on hold.")
            await self.provider.resume(call.id)
            await self._set(call, CallStatus.IN_PROGRESS)
            self._talk(call, self._in_language(call, _RESUMED_LINE, roman_urdu.RESUMED_LINE))

    async def transfer(self, call_id: uuid.UUID, target: str | None, *, stopped: bool = False) -> None:
        """Ring a colleague. Success is only recorded when the provider confirms that they answered."""
        call = self._active(call_id)
        if not self.provider.capabilities.transfer:
            raise NotSupportedError(f"{self.provider.name} cannot transfer this call.")
        targets = self.handoff_targets
        wanted = dial_target(target, self.settings) if target else await self._first_reachable(targets)
        if wanted is None or wanted not in targets:
            raise CallNotPermittedError("Calls can only be transferred to TELEPHONY_HANDOFF_TARGETS.")
        async with call.lock:
            if call.ended or call.status not in (CallStatus.IN_PROGRESS, CallStatus.ON_HOLD):
                raise CallStateError("Only an answered call can be transferred.")
            if not stopped:
                await self._stop_session(call, "transfer")
            call.handoff = HandoffStatus.REQUESTED
            await self._set(
                call, CallStatus.TRANSFERRING,
                handoff_status=HandoffStatus.REQUESTED, handoff_target=wanted, handoff_reason=None,
            )
            try:
                await self.provider.transfer(
                    call.id, wanted, caller_id=self.settings.telephony_caller_id,
                    timeout_s=self.settings.telephony_handoff_timeout_s,
                )
                return
            except TelephonyError as exc:
                failed = TransferFailed(call.id, exc.message)
        await self.on_event(failed)  # back to the AI

    # --- the end --------------------------------------------------------------------------------------------------

    async def _set(self, call: ActiveCall, status: CallStatus, **values: Any) -> None:
        call.status = status
        await self.store.update(call.id, status=status, **values)
        logger.info("Call status", extra={"call_id": str(call.id), "status": status.value})

    async def _finalize(self, call: ActiveCall, outcome: Outcome, reason: str | None) -> None:
        if call.ended:
            return
        call.ended = True
        talked = time.monotonic() - call.answered_at if call.answered_at is not None else 0.0
        status = CallStatus(outcome.value)
        if call.answered_at is not None and status is not CallStatus.FAILED:
            status = CallStatus.COMPLETED
        elif call.direction is CallDirection.INBOUND and call.answered_at is None and call.result != "not_accepted":
            status, reason = CallStatus.NO_ANSWER, "The caller hung up before the call was answered"
        if status is CallStatus.COMPLETED:
            result = "provider_disconnected" if reason == "provider_disconnected" else call.result or "customer_hung_up"
            reason = reason if result in ("provider_disconnected", "audio_failed") else None
        else:
            result = call.result if call.result == "not_accepted" else status.value
        values: dict[str, Any] = {"result": result, "failure_reason": reason[:300] if reason else None}
        if call.status is CallStatus.TRANSFERRING:
            values |= {"handoff_status": HandoffStatus.FAILED, "handoff_reason": "The call ended before anyone answered"}
        try:
            if call.session is not None:
                await call.session.stop("call_ended")
            if call.timer is not None:
                call.timer.cancel()
            await self._set(call, status, ended_at=datetime.now(UTC), duration_s=round(talked, 1), **values)
        except Exception:  # noqa: BLE001
            logger.exception("Could not save the end of a call", extra={"call_id": str(call.id)})
        finally:
            self.calls.pop(call.id, None)
            call.done.set()
        self._spawn(self._after_call(call.id, call.conversation_id))

    async def _after_call(self, call_id: uuid.UUID, conversation_id: uuid.UUID | None) -> None:
        if self._crm is not None:
            await self._crm.call_ended(call_id)
        if conversation_id is not None and self.settings.sales_analyze_after_call:
            await self._summarise(conversation_id)
            if self._crm is not None:
                await self._crm.summary_ready(call_id)

    async def _summarise(self, conversation_id: uuid.UUID) -> None:
        """The model's summary for the sales team. Live calls come first: they need the same GPU."""
        conversations = self._engine().conversations
        if conversations.sales is None:
            return
        while self._sessions_in_use():
            await asyncio.sleep(5)
        try:
            await analyze(conversation_id, llm=conversations.llm, store=conversations.sales.store)
        except (AssessmentNotFoundError, NothingToAnalyzeError):
            pass  # nobody said anything
        except Exception as exc:  # noqa: BLE001 - can be requested again through the API
            logger.warning("The call could not be summarised: %s", type(exc).__name__)

    # --- recordings ---------------------------------------------------------------------------------------------------

    async def _start_recording(self, call: ActiveCall) -> None:
        name = f"call-{call.id}"
        try:
            await self.provider.start_recording(call.id, name)
        except TelephonyError as exc:
            logger.warning("Recording could not be started: %s", exc.message)
            return
        expires = datetime.now(UTC) + timedelta(days=self.settings.telephony_recording_retention_days)
        await self.store.update(call.id, recorded=True, recording_name=name, recording_expires_at=expires)

    async def delete_recording(self, call: Call) -> None:
        if call.recording_name:
            await self.provider.delete_recording(call.recording_name)
            await self.store.update(call.id, recording_name=None, recording_expires_at=None)

    async def _purge_recordings(self) -> None:
        while True:
            try:
                for call in await self.store.expired_recordings():
                    if call.provider == self.provider.name:
                        await self.delete_recording(call)
            except Exception as exc:  # noqa: BLE001 - try again at the next round
                logger.warning("Could not remove expired recordings: %s", type(exc).__name__)
            await asyncio.sleep(3600)
