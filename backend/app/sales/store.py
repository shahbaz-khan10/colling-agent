"""Leads, assessments, outcomes and analytics (PostgreSQL)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, TypeVar

import anyio
from sqlalchemy import Select, case, distinct, func, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.crm.service import set_status
from app.core.exceptions import ConflictError, NotFoundError
from app.models import (
    Appointment,
    Call,
    Conversation,
    ConversationChannel,
    ConversationMessage,
    Customer,
    DoNotCall,
    HandoffStatus,
    Lead,
    LeadAssessment,
    LeadStatus,
    OutcomeType,
    PipelineStatus,
    Product,
    SalesOutcome,
)

T = TypeVar("T")


class LeadNotFoundError(NotFoundError):
    code = "lead_not_found"


class AssessmentNotFoundError(NotFoundError):
    code = "assessment_not_found"


class OutcomeExistsError(ConflictError):
    code = "outcome_exists"


@dataclass
class AssessmentData:
    """The computed values of one conversation, ready to be stored."""

    score: int
    band: str
    stage: str
    factors: list[dict[str, Any]]
    profile: dict[str, Any]
    objections: list[dict[str, Any]]
    purchase_intent: bool
    declined_sequence: int | None
    handoff_sequence: int | None
    handoff_reason: str | None
    stop_calling: bool
    has_signals: bool


BUYER_FOLLOW_UP = "The customer wants to buy or arrange the next step (visit, demo or order): call back to arrange it."

@dataclass
class Analytics:
    total_calls: int = 0
    answered_calls: int = 0
    conversations: int = 0
    leads: int = 0
    interested_leads: int = 0
    qualified_leads: int = 0
    declined_leads: int = 0
    purchase_intents: int = 0
    objections: dict[str, int] = field(default_factory=dict)
    handoffs_requested: int = 0
    handoffs_successful: int = 0
    handoffs_failed: int = 0
    purchases: int = 0
    revenue: dict[str, float] = field(default_factory=dict)
    other_outcomes: dict[str, int] = field(default_factory=dict)


class SalesStore:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        return await anyio.to_thread.run_sync(partial(fn, *args, **kwargs))

    # --- keeping the assessment up to date ---------------------------------------------

    def _messages(self, conversation_id: uuid.UUID) -> list[ConversationMessage]:
        with self._session_factory() as session:
            return list(
                session.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == conversation_id)
                    .order_by(ConversationMessage.sequence)
                ).all()
            )

    def _lead_for(self, session: Session, conversation: Conversation) -> Lead:
        call = session.scalars(
            select(Call).where(Call.conversation_id == conversation.id).order_by(Call.created_at.desc()).limit(1)
        ).first()
        if call is not None and call.lead_id is not None and (known := session.get(Lead, call.lead_id)):
            return known
        number = call.phone_number if call is not None and call.phone_number != "anonymous" else None
        # Two calls from one number at the same moment still give one lead.
        if number:
            session.execute(insert(Lead).values(id=uuid.uuid4(), phone_number=number).on_conflict_do_nothing())
            lead = session.scalars(select(Lead).where(Lead.phone_number == number)).one()
        else:
            session.execute(insert(Lead).values(id=uuid.uuid4(), conversation_id=conversation.id).on_conflict_do_nothing())
            lead = session.scalars(select(Lead).where(Lead.conversation_id == conversation.id)).one()
        if call is not None and call.lead_id is None:
            call.lead_id = lead.id
        return lead

    def _save(self, conversation_id: uuid.UUID, data: AssessmentData) -> LeadAssessment | None:
        with self._session_factory() as session:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None:
                return None
            row = session.scalars(
                select(LeadAssessment).where(LeadAssessment.conversation_id == conversation_id)
            ).first()
            is_call = session.scalar(
                select(func.count()).select_from(Call).where(Call.conversation_id == conversation_id)
            )
            if not data.has_signals and not (is_call and conversation.message_count):
                # "Hi" in a chat is not a lead; neither is a conversation that was cleared.
                if row is not None:
                    self._withdraw(session, row)
                    session.commit()
                return None
            lead = session.get(Lead, row.lead_id) if row else self._lead_for(session, conversation)
            assert lead is not None
            session.refresh(lead, with_for_update=True)
            times: dict[int, datetime] = {
                seq: at
                for seq, at in session.execute(
                    select(ConversationMessage.sequence, ConversationMessage.created_at).where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.sequence.in_(
                            [x for x in (data.declined_sequence, data.handoff_sequence) if x]
                        ),
                    )
                ).all()
            }
            if row is None:
                row = LeadAssessment(lead_id=lead.id, conversation_id=conversation_id)
                session.add(row)
            row.score, row.band, row.stage = data.score, data.band, data.stage
            row.factors, row.profile, row.objections = data.factors, data.profile, data.objections
            row.purchase_intent, row.declined = data.purchase_intent, data.declined_sequence is not None
            row.handoff_requested_at = times.get(data.handoff_sequence or -1)
            row.handoff_reason = data.handoff_reason
            row.message_count, row.last_message_at = conversation.message_count, conversation.last_message_at
            session.flush()
            self._update_lead(
                session, lead, row, declined_at=times.get(data.declined_sequence or -1), stop=data.stop_calling
            )
            session.commit()
            session.refresh(row)
            return row

    def _withdraw(self, session: Session, row: LeadAssessment) -> None:
        lead = session.get(Lead, row.lead_id)
        conversation_id = row.conversation_id
        session.delete(row)
        session.flush()
        if lead is not None and lead.conversation_id == conversation_id:
            session.delete(lead)

    def _update_lead(
        self, session: Session, lead: Lead, row: LeadAssessment, *, declined_at: datetime | None, stop: bool
    ) -> None:
        newest = session.scalar(
            select(LeadAssessment.id)
            .where(LeadAssessment.lead_id == lead.id)
            .order_by(LeadAssessment.last_message_at.desc().nulls_last())
            .limit(1)
        )
        if newest == row.id:
            blocked = stop or bool(
                lead.phone_number
                and session.scalar(select(DoNotCall.id).where(DoNotCall.phone_number == lead.phone_number))
            )
            bought = session.scalar(
                select(SalesOutcome.id)
                .where(SalesOutcome.lead_id == lead.id, SalesOutcome.type == OutcomeType.PURCHASE)
                .limit(1)
            )
            lead.score, lead.declined_at = row.score, declined_at
            if blocked:
                lead.status = LeadStatus.DO_NOT_CONTACT
            elif bought:
                lead.status = LeadStatus.CONVERTED
            else:
                lead.status = LeadStatus(row.band)
        wanted = [LeadAssessment.lead_id == lead.id, LeadAssessment.handoff_requested_at.is_not(None)]
        if lead.follow_up_resolved_at is not None:
            wanted.append(LeadAssessment.handoff_requested_at > lead.follow_up_resolved_at)
        request = session.scalars(
            select(LeadAssessment).where(*wanted).order_by(LeadAssessment.handoff_requested_at.desc()).limit(1)
        ).first()
        lead.follow_up_required = request is not None
        lead.follow_up_reason = request.handoff_reason if request else None
        if request is None and lead.status not in (LeadStatus.DO_NOT_CONTACT, LeadStatus.CONVERTED):
            # The AI tells a buyer that the team will call back to complete it, so that call must be planned.
            buying = [LeadAssessment.lead_id == lead.id, LeadAssessment.purchase_intent.is_(True)]
            if lead.follow_up_resolved_at is not None:
                buying.append(LeadAssessment.last_message_at > lead.follow_up_resolved_at)
            if session.scalar(select(LeadAssessment.id).where(*buying).limit(1)) is not None:
                lead.follow_up_required, lead.follow_up_reason = True, BUYER_FOLLOW_UP

    def _save_insights(self, conversation_id: uuid.UUID, insights: dict[str, Any]) -> LeadAssessment:
        with self._session_factory() as session:
            row = self._assessment(session, conversation_id)
            row.insights, row.insights_at = insights, datetime.now(UTC)
            session.commit()
            session.refresh(row)
            return row

    @staticmethod
    def _assessment(session: Session, conversation_id: uuid.UUID) -> LeadAssessment:
        row = session.scalars(select(LeadAssessment).where(LeadAssessment.conversation_id == conversation_id)).first()
        if row is None:
            raise AssessmentNotFoundError("There is no sales assessment for this conversation.")
        return row

    def _declined_at(self, number: str) -> datetime | None:
        with self._session_factory() as session:
            return session.scalar(
                select(Lead.declined_at).where(Lead.phone_number == number, Lead.status == LeadStatus.DECLINED)
            )

    # --- leads -------------------------------------------------------------------------------

    @staticmethod
    def _lead(session: Session, lead_id: uuid.UUID) -> Lead:
        lead = session.get(Lead, lead_id)
        if lead is None:
            raise LeadNotFoundError(f"Lead {lead_id} was not found.")
        return lead

    def _list(
        self,
        *,
        status: LeadStatus | None,
        min_score: int | None,
        follow_up: bool | None,
        phone_number: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Lead], int]:
        stmt = select(Lead)
        if status is not None:
            stmt = stmt.where(Lead.status == status)
        if min_score is not None:
            stmt = stmt.where(Lead.score >= min_score)
        if follow_up is not None:
            stmt = stmt.where(Lead.follow_up_required.is_(follow_up))
        if phone_number is not None:
            stmt = stmt.where(Lead.phone_number == phone_number)
        order = (Lead.follow_up_required.desc(), Lead.score.desc(), Lead.updated_at.desc(), Lead.id)
        with self._session_factory() as session:
            total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            return list(session.scalars(stmt.order_by(*order).limit(limit).offset(offset)).all()), total

    def _detail(self, lead_id: uuid.UUID) -> tuple[Lead, list[LeadAssessment], list[SalesOutcome]]:
        with self._session_factory() as session:
            lead = self._lead(session, lead_id)
            assessments = session.scalars(
                select(LeadAssessment)
                .where(LeadAssessment.lead_id == lead_id)
                .order_by(LeadAssessment.last_message_at.desc().nulls_last())
                .limit(50)
            ).all()
            outcomes = session.scalars(
                select(SalesOutcome).where(SalesOutcome.lead_id == lead_id).order_by(SalesOutcome.occurred_at.desc())
            ).all()
            return lead, list(assessments), list(outcomes)

    def _update(self, lead_id: uuid.UUID, values: dict[str, Any]) -> Lead:
        with self._session_factory() as session:
            lead = self._lead(session, lead_id)
            if values.pop("follow_up_done", None):
                lead.follow_up_resolved_at = datetime.now(UTC)
                lead.follow_up_required, lead.follow_up_reason = False, None
            for key, value in values.items():
                setattr(lead, key, value)
            session.commit()
            session.refresh(lead)
            return lead

    def _delete(self, lead_id: uuid.UUID) -> None:
        with self._session_factory() as session:
            session.delete(self._lead(session, lead_id))
            session.commit()

    def _add_outcome(self, lead_id: uuid.UUID, values: dict[str, Any]) -> SalesOutcome:
        with self._session_factory() as session:
            lead = self._lead(session, lead_id)
            if values.get("product_id") and session.get(Product, values["product_id"]) is None:
                raise NotFoundError("This product was not found.")
            if values.get("reference") and session.scalar(
                select(SalesOutcome.id).where(
                    SalesOutcome.type == values["type"], SalesOutcome.reference == values["reference"]
                )
            ):
                raise OutcomeExistsError("This reference was already reported.")
            row = SalesOutcome(lead_id=lead_id, **values)
            session.add(row)
            if row.type is OutcomeType.PURCHASE and lead.status is not LeadStatus.DO_NOT_CONTACT:
                lead.status = LeadStatus.CONVERTED
            if row.type is OutcomeType.PURCHASE and lead.customer_id and (who := session.get(Customer, lead.customer_id)):
                set_status(session, lead, who, PipelineStatus.CONVERTED, reason="A purchase was confirmed.")
            session.commit()
            session.refresh(row)
            return row

    # --- analytics ------------------------------------------------------------------------------

    def _analytics(
        self,
        since: datetime | None,
        until: datetime | None,
        channels: list[ConversationChannel],
        interested_from: int,
        qualified_from: int,
    ) -> Analytics:
        def within(stmt: Select[Any], column: Any) -> Select[Any]:
            if since is not None:
                stmt = stmt.where(column >= since)
            return stmt.where(column < until) if until is not None else stmt

        a = Analytics()
        with self._session_factory() as session:
            calls = select(
                func.count(),
                func.count(Call.answered_at),
                func.sum(case((Call.handoff_status == HandoffStatus.COMPLETED, 1), else_=0)),
                func.sum(case((Call.handoff_status == HandoffStatus.FAILED, 1), else_=0)),
            )
            a.total_calls, a.answered_calls, a.handoffs_successful, a.handoffs_failed = (
                int(x or 0) for x in session.execute(within(calls, Call.created_at)).one()
            )

            base = within(
                select(LeadAssessment)
                .join(Conversation, Conversation.id == LeadAssessment.conversation_id)
                .where(Conversation.channel.in_(channels)),
                LeadAssessment.last_message_at,
            ).subquery()
            c = base.c
            lead = distinct(c.lead_id)
            row = session.execute(
                select(
                    func.count(),
                    func.count(lead),
                    func.count(lead).filter(c.declined.is_(False), c.score >= interested_from),
                    func.count(lead).filter(c.declined.is_(False), c.score >= qualified_from),
                    func.count(lead).filter(c.declined.is_(True)),
                    func.count().filter(c.purchase_intent.is_(True)),
                    func.count().filter(c.handoff_requested_at.is_not(None)),
                ).select_from(base)
            ).one()
            a.conversations, a.leads, a.interested_leads, a.qualified_leads = (int(x) for x in row[:4])
            a.declined_leads, a.purchase_intents, a.handoffs_requested = (int(x) for x in row[4:])

            item = func.jsonb_array_elements(c.objections).table_valued("value").lateral()
            kind = item.c.value.op("->>")("type")
            found = session.execute(select(kind, func.count()).select_from(base).join(item, true()).group_by(kind))
            a.objections = {str(name): int(count) for name, count in found.all()}

            outcomes = within(
                select(SalesOutcome.type, SalesOutcome.currency, func.count(), func.sum(SalesOutcome.amount)),
                SalesOutcome.occurred_at,
            ).group_by(SalesOutcome.type, SalesOutcome.currency)
            for type_, currency, count, total in session.execute(outcomes).all():
                if type_ is OutcomeType.PURCHASE:
                    a.purchases += int(count)
                    if total is not None and currency:
                        a.revenue[currency] = float(total)
                else:
                    a.other_outcomes[type_.value] = a.other_outcomes.get(type_.value, 0) + int(count)
        return a

    # --- async API ---------------------------------------------------------------------------------

    # --- closing: visits and callbacks --------------------------------------------------------

    def _active_visit(self, conversation_id: uuid.UUID) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.scalars(
                select(Appointment).where(
                    Appointment.conversation_id == conversation_id, Appointment.kind == "visit",
                    Appointment.status.in_(("booked", "requested")),
                ).order_by(Appointment.created_at.desc()).limit(1)
            ).first()
            return {"status": row.status, "when": row.when_text, "product": row.product_name, "label": row.label} if row else None

    def _visit_times(self, start: datetime, end: datetime) -> list[datetime]:
        with self._session_factory() as session:
            return list(session.scalars(
                select(Appointment.starts_at).where(
                    Appointment.kind == "visit", Appointment.status == "booked",
                    Appointment.starts_at >= start, Appointment.starts_at < end,
                )
            ).all())

    def _book(self, conversation_id: uuid.UUID, values: dict[str, Any]) -> uuid.UUID:
        with self._session_factory() as session:
            if values["kind"] == "visit":  # one visit per conversation: a new one replaces the old
                for old in session.scalars(select(Appointment).where(
                    Appointment.conversation_id == conversation_id, Appointment.kind == "visit",
                    Appointment.status.in_(("booked", "requested")),
                )).all():
                    old.status = "cancelled"
            row = Appointment(conversation_id=conversation_id, **values)
            session.add(row)
            session.commit()
            return row.id

    async def active_visit(self, conversation_id: uuid.UUID) -> dict[str, Any] | None:
        return await self._run(self._active_visit, conversation_id)

    async def visit_times(self, start: datetime, end: datetime) -> list[datetime]:
        return await self._run(self._visit_times, start, end)

    async def book(self, conversation_id: uuid.UUID, values: dict[str, Any]) -> uuid.UUID:
        return await self._run(self._book, conversation_id, values)

    async def messages(self, conversation_id: uuid.UUID) -> list[ConversationMessage]:
        return await self._run(self._messages, conversation_id)

    async def save(self, conversation_id: uuid.UUID, data: AssessmentData) -> LeadAssessment | None:
        return await self._run(self._save, conversation_id, data)

    async def save_insights(self, conversation_id: uuid.UUID, insights: dict[str, Any]) -> LeadAssessment:
        return await self._run(self._save_insights, conversation_id, insights)

    async def assessment(self, conversation_id: uuid.UUID) -> LeadAssessment:
        def run() -> LeadAssessment:
            with self._session_factory() as session:
                return self._assessment(session, conversation_id)

        return await self._run(run)

    async def declined_at(self, number: str) -> datetime | None:
        return await self._run(self._declined_at, number)

    async def detail(self, lead_id: uuid.UUID) -> tuple[Lead, list[LeadAssessment], list[SalesOutcome]]:
        return await self._run(self._detail, lead_id)

    async def update(self, lead_id: uuid.UUID, values: dict[str, Any]) -> Lead:
        return await self._run(self._update, lead_id, values)

    async def delete(self, lead_id: uuid.UUID) -> None:
        await self._run(self._delete, lead_id)

    async def add_outcome(self, lead_id: uuid.UUID, values: dict[str, Any]) -> SalesOutcome:
        return await self._run(self._add_outcome, lead_id, values)

    async def analytics(self, *args: Any) -> Analytics:
        return await self._run(self._analytics, *args)

    async def find(self, **filters: Any) -> tuple[list[Lead], int]:
        return await self._run(self._list, **filters)
