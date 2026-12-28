"""After a call: enter it in the CRM.

Takes what Phase 7 found in the conversation (with the customer's words as evidence)
and adds it to the customer and the lead. Rules:

- nothing is overwritten with an empty value, and no detail a person entered is changed;
- a lead only moves forward, and only for a reason that is written to the timeline;
- running twice for the same call changes nothing the second time;
- nobody is called because of this: a follow-up is a task for a person."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import anyio
from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger
from app.crm.service import erase_customer, log, set_status
from app.models import (
    Activity,
    Appointment,
    ActivityKind,
    Call,
    CallDirection,
    Conversation,
    ConversationMessage,
    Customer,
    FollowUp,
    FollowUpKind,
    FollowUpStatus,
    HandoffStatus,
    Lead,
    LeadAssessment,
    LeadStatus,
    MessageRole,
    Organization,
    PipelineStatus,
    Product,
)
from app.sales.store import BUYER_FOLLOW_UP

logger = get_logger("app.crm.sync")

_NUMBER = re.compile(r"\+?\d{2,20}")  # not "anonymous", "erased" or another text from the phone network
_RANK = {
    PipelineStatus.NEW: 0, PipelineStatus.CONTACTED: 1, PipelineStatus.INTERESTED: 2,
    PipelineStatus.FOLLOW_UP: 3, PipelineStatus.QUALIFIED: 4,
}
_NAME = re.compile(
    r"\b(?:[Mm]y name is|[Mm]y name's|I am called|I'm called)\s+([A-Z][a-z'’-]{1,20}(?:\s+[A-Z][a-z'’-]{1,20})?)"
    r"(?=\s*(?:[.,!]|$|and\b|from\b))"
)


def find_organization(db: Session, settings: Settings) -> uuid.UUID | None:
    """Who owns phone calls: the configured organization, or the only one there is."""
    stmt = select(Organization.id).where(Organization.is_active.is_(True))
    if settings.crm_organization:
        return db.scalar(stmt.where(Organization.slug == settings.crm_organization))
    found = db.scalars(stmt.limit(2)).all()
    return found[0] if len(found) == 1 else None


def _customer_for(db: Session, call: Call, organization_id: uuid.UUID) -> Customer | None:
    if not _NUMBER.fullmatch(call.phone_number):
        return None
    query = select(Customer).where(Customer.organization_id == organization_id, Customer.phone_number == call.phone_number)
    if (known := db.scalars(query.with_for_update()).first()) is not None:
        return known
    # Called for a lead on another number of the same customer.
    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    if lead is not None and lead.customer_id is not None and call.direction is CallDirection.OUTBOUND:
        owner = db.get(Customer, lead.customer_id, with_for_update=True)
        if owner is not None and owner.organization_id == organization_id:
            if owner.phone_number is None:
                owner.phone_number = call.phone_number
            return owner
    source = "Incoming call" if call.direction is CallDirection.INBOUND else "Outgoing call"
    new_id = uuid.uuid4()
    # Two calls at the same moment still give one customer.
    db.execute(
        insert(Customer)
        .values(id=new_id, organization_id=organization_id, phone_number=call.phone_number, source=source)
        .on_conflict_do_nothing()
    )
    customer = db.scalars(query.with_for_update()).one()
    if customer.id == new_id:
        log(db, customer, ActivityKind.CUSTOMER_CREATED, f"Customer added from a call ({source.lower()})", at=call.started_at)
    return customer


def _outcome(call: Call) -> str:
    direction = "Incoming" if call.direction is CallDirection.INBOUND else "Outgoing"
    result = (call.result or call.status.value).replace("_", " ")
    if call.answered_at is None:
        return f"{direction} call, not connected: {result}"
    minutes, seconds = divmod(round(call.duration_s or 0), 60)
    return f"{direction} call, {f'{minutes} min ' if minutes else ''}{seconds} s: {result}"


def plain_summary(call: Call, a: LeadAssessment | None, spoke: bool) -> str | None:
    """Built from stored facts; used until (or when no) summary by the language model exists."""
    if call.answered_at is None:
        return None
    if not spoke:
        return "The customer did not say anything."
    if a is None:
        return "The customer talked to the assistant. Nothing about a purchase was recognised."
    p = a.profile or {}
    parts = []
    if names := [x["name"] for x in p.get("products_discussed") or [] if not x.get("rejected")]:
        parts.append(f"They talked about {', '.join(names[:3])}.")
    if budget := p.get("budget"):
        parts.append(f"Budget: up to {budget['amount']} {budget.get('currency') or ''}".rstrip() + ".")
    if concerns := [o["type"].replace("_", " ") for o in a.objections or [] if o["type"] != "not_interested"]:
        parts.append(f"Concerns: {', '.join(concerns)}.")
    if a.declined:
        parts.append("The customer declined.")
    elif a.purchase_intent:
        parts.append("The customer wants to buy. No order was placed.")
    if a.handoff_requested_at:
        parts.append("The customer asked for a person.")
    return " ".join(parts) or "A short conversation without a clear interest."


def _learn(db: Session, call: Call, lead: Lead, customer: Customer, a: LeadAssessment, settings: Settings) -> None:
    """Add what the customer said to the lead."""
    at = call.ended_at or datetime.now(UTC)
    p, manual = a.profile or {}, set(lead.manual_fields or [])

    requirements = [dict(r) for r in lead.requirements or []]
    known = {str(r["text"]).lower(): r for r in requirements}
    for need in p.get("needs") or []:
        text = need["evidence"]["quote"]
        if (old := known.get(text.lower())) is not None:
            if old.get("source") == "call":
                old["replaced"] = bool(need.get("replaced"))
            continue
        entry = {"text": text, "kind": need["kind"], "source": "call", "replaced": bool(need.get("replaced"))}
        requirements.append(entry)
        known[text.lower()] = entry
    lead.requirements = requirements[-60:]

    objections = {o["type"]: dict(o) for o in lead.objections or []}
    for o in a.objections or []:
        objections[o["type"]] = {"type": o["type"], "quote": o["evidence"]["quote"], "last_at": at.isoformat()}
    lead.objections = list(objections.values())

    if (budget := p.get("budget")) and "budget" not in manual:
        try:
            amount = Decimal(budget["amount"])
        except InvalidOperation:
            amount = Decimal(-1)
        if 0 <= amount < 10**12:
            lead.budget_amount = amount
            lead.budget_currency = budget.get("currency") or lead.budget_currency or settings.knowledge_default_currency
    if (timeline := p.get("timeline")) and timeline.get("when") and "timeline" not in manual:
        lead.timeline = str(timeline["when"])[:200]

    discussed = [x for x in p.get("products_discussed") or [] if not x.get("rejected")]
    selected = next((x for x in discussed if x["product_id"] == p.get("selected_product")), None)
    interested = lead.status in (LeadStatus.INTERESTED, LeadStatus.QUALIFIED, LeadStatus.CONVERTED)
    favourite = selected or (discussed[-1] if discussed and interested else None)
    if favourite and "product" not in manual:
        product = db.get(Product, uuid.UUID(favourite["product_id"]))
        lead.product_id, lead.product_name = product.id if product else None, favourite["name"][:200]
    logged = set(db.scalars(
        select(Activity.data["product_id"].astext).where(
            Activity.lead_id == lead.id, Activity.kind == ActivityKind.PRODUCT_INTEREST
        )
    ).all())
    for x in discussed:
        if x["product_id"] not in logged:
            wanted = x is selected
            log(
                db, customer, ActivityKind.PRODUCT_INTEREST, f"{'Wants' if wanted else 'Talked about'}: {x['name']}", lead=lead,
                at=at, call_id=call.id, data={"product_id": x["product_id"], "wanted": wanted},
            )

    if a.declined:
        lead.buying_intent = "declined"
    elif a.purchase_intent:
        lead.buying_intent = "wants_to_buy"
    elif interested:
        lead.buying_intent = "interested"


def _quote(a: LeadAssessment, objection: str) -> str:
    found = next((o["evidence"]["quote"] for o in a.objections or [] if o["type"] == objection), None)
    return f'"{found}"' if found else ""


def _advance(db: Session, call: Call, lead: Lead, customer: Customer, a: LeadAssessment) -> None:
    """Move the lead when the call gives a reason to."""
    current, by_person = lead.pipeline_status, "status" in (lead.manual_fields or [])
    if current is PipelineStatus.CONVERTED:
        return
    target: PipelineStatus | None = None
    reason = ""
    if lead.status is LeadStatus.CONVERTED:
        target, reason = PipelineStatus.CONVERTED, "A purchase was confirmed."
    elif lead.status is LeadStatus.DO_NOT_CONTACT:
        target, reason = PipelineStatus.LOST, "The customer asked not to be contacted."
    elif a.declined:
        target, reason = PipelineStatus.LOST, f"The customer declined. {_quote(a, 'not_interested')}".strip()
    elif lead.status is LeadStatus.QUALIFIED:
        target, reason = PipelineStatus.QUALIFIED, f"Score {a.score} after the call."
    elif lead.follow_up_required:
        target, reason = PipelineStatus.FOLLOW_UP, "The customer asked for a person."
    elif lead.status is LeadStatus.INTERESTED:
        target, reason = PipelineStatus.INTERESTED, f"Score {a.score} after the call."
    else:
        target, reason = PipelineStatus.CONTACTED, "The customer was reached."

    if target in _RANK:
        if current is PipelineStatus.LOST:
            # Only new interest reopens a lead, and never one that a person closed.
            if by_person or _RANK[target] < 2:
                return
        elif _RANK[target] <= _RANK[current]:
            return
    elif target is PipelineStatus.LOST and by_person and lead.status is not LeadStatus.DO_NOT_CONTACT and _RANK.get(current, 0) >= 2:
        # A person judged otherwise; the refusal is visible in the assessment and on the timeline.
        log(
            db, customer, ActivityKind.LEAD_UPDATED, f"{reason} The status was set by a person and stays.", lead=lead,
            at=call.ended_at, call_id=call.id,
        )
        return
    set_status(db, lead, customer, target, reason=reason, at=call.ended_at, call_id=call.id)


def _person_wanted(db: Session, call: Call, lead: Lead, customer: Customer, settings: Settings) -> None:
    if lead.status is LeadStatus.DO_NOT_CONTACT:
        open_calls = select(FollowUp).where(
            FollowUp.customer_id == customer.id, FollowUp.kind == FollowUpKind.CALL, FollowUp.status == FollowUpStatus.PENDING
        )
        for task in db.scalars(open_calls).all():
            task.status, task.closed_at = FollowUpStatus.CANCELLED, datetime.now(UTC)
            log(
                db, customer, ActivityKind.FOLLOW_UP, "Follow-up cancelled: the customer does not want to be called",
                at=call.ended_at, follow_up_id=task.id, call_id=call.id,
                data={"due_at": task.due_at.isoformat(), "status": "cancelled"},
            )
        return
    if not lead.follow_up_required:
        return
    if call.handoff_status is HandoffStatus.COMPLETED:
        # They got their person on this call.
        lead.follow_up_resolved_at, lead.follow_up_required, lead.follow_up_reason = datetime.now(UTC), False, None
        return
    if db.scalar(
        select(FollowUp.id).where(
            FollowUp.lead_id == lead.id, FollowUp.automatic.is_(True), FollowUp.status == FollowUpStatus.PENDING
        ).limit(1)
    ):
        return
    row = FollowUp(
        id=uuid.uuid4(), organization_id=customer.organization_id, customer_id=customer.id, lead_id=lead.id,
        kind=FollowUpKind.CALL, status=FollowUpStatus.PENDING, notes=lead.follow_up_reason, automatic=True,
        due_at=(call.ended_at or datetime.now(UTC)) + timedelta(hours=settings.crm_follow_up_hours),
        assigned_to=lead.assigned_to or customer.assigned_to,
    )
    db.add(row)
    db.flush()
    log(
        db, customer, ActivityKind.FOLLOW_UP,
        "Follow-up planned: the customer wants to buy" if lead.follow_up_reason == BUYER_FOLLOW_UP
        else "Follow-up planned: the customer asked for a person", lead=lead, at=call.ended_at,
        follow_up_id=row.id, call_id=call.id, data={"due_at": row.due_at.isoformat(), "status": "pending"},
    )


def _appointments(db: Session, call: Call, lead: Lead | None, customer: Customer) -> None:
    """Test drives and callbacks the AI arranged on this call become follow-ups (once each)."""
    rows = db.scalars(
        select(Appointment).where(
            Appointment.conversation_id == call.conversation_id, Appointment.follow_up_id.is_(None),
            Appointment.status.in_(("booked", "requested")),
        ).order_by(Appointment.created_at)
    ).all()
    for appt in rows:
        visit = appt.kind == "visit"
        what = f"{(appt.label or 'Visit').capitalize()}{f': {appt.product_name}' if appt.product_name else ''}"
        notes = (f"{what}, {appt.when_text}. Booked by the AI on a call." if appt.status == "booked"
                 else f"{what}, {appt.when_text}. Requested on a call: call the customer to confirm the time.") if visit \
            else f"The customer asked for a call back {appt.when_text}."
        row = FollowUp(
            id=uuid.uuid4(), organization_id=customer.organization_id, customer_id=customer.id,
            lead_id=lead.id if lead else None,
            kind=FollowUpKind.MEETING if visit and appt.status == "booked" else FollowUpKind.CALL,
            status=FollowUpStatus.PENDING, notes=notes, automatic=True,
            due_at=appt.starts_at or (call.ended_at or datetime.now(UTC)),
            assigned_to=(lead.assigned_to if lead else None) or customer.assigned_to,
        )
        db.add(row)
        db.flush()
        appt.follow_up_id = row.id
        log(db, customer, ActivityKind.FOLLOW_UP, notes, lead=lead, at=call.ended_at, follow_up_id=row.id,
            call_id=call.id, data={"due_at": row.due_at.isoformat(), "status": "pending"})


def enter_call(db: Session, call_id: uuid.UUID, settings: Settings) -> bool:
    """Enter one finished call. False when there is nothing to do, or no organization yet."""
    call = db.scalars(select(Call).where(Call.id == call_id).with_for_update()).first()
    if call is None or call.ended_at is None or call.crm_synced_at is not None:
        return False
    organization_id = call.organization_id or find_organization(db, settings)
    if organization_id is None:
        return False
    call.organization_id = organization_id
    customer = _customer_for(db, call, organization_id)
    assessment = db.scalars(
        select(LeadAssessment).where(LeadAssessment.conversation_id == call.conversation_id)
    ).first() if call.conversation_id else None
    said = db.scalars(
        select(ConversationMessage.content)
        .where(ConversationMessage.conversation_id == call.conversation_id, ConversationMessage.role == MessageRole.USER)
        .order_by(ConversationMessage.sequence)
    ).all() if call.conversation_id else []
    call.summary = plain_summary(call, assessment, bool(said))
    call.crm_synced_at = datetime.now(UTC)
    if customer is None:
        db.commit()
        return True

    call.customer_id = customer.id
    if call.answered_at is not None:
        customer.last_interaction_at = max(filter(None, (customer.last_interaction_at, call.ended_at)))
    if customer.full_name is None:
        heard = next((m.group(1) for text in said if (m := _NAME.search(text.replace("’", "'")))), None)
        if heard:
            customer.full_name = heard
            log(db, customer, ActivityKind.CUSTOMER_UPDATED, f"Name heard on a call: {heard}. Please check it.", at=call.ended_at, call_id=call.id)

    lead_id = assessment.lead_id if assessment else call.lead_id
    lead = db.get(Lead, lead_id, with_for_update=True) if lead_id else None
    if lead is not None and lead.customer_id not in (None, customer.id):
        lead = None  # belongs to someone else; never mix two customers
    if lead is not None:
        if lead.customer_id is None:
            lead.customer_id, lead.organization_id = customer.id, organization_id
            lead.source = lead.source or customer.source
            log(db, customer, ActivityKind.LEAD_CREATED, "Lead added from a call", lead=lead, at=call.started_at, call_id=call.id)
        call.lead_id = lead.id
    entry = log(
        db, customer, ActivityKind.CALL, _outcome(call), lead=lead, at=call.started_at, call_id=call.id,
        data={
            "direction": call.direction.value, "status": call.status.value, "outcome": call.result,
            "duration_s": call.duration_s, "handoff_status": call.handoff_status.value, "summary": call.summary,
        },
    )
    db.flush()
    if call.handoff_status is HandoffStatus.COMPLETED:
        log(db, customer, ActivityKind.INTERACTION, "Talked to a colleague after the hand-over", lead=lead, at=call.ended_at, call_id=call.id)
    if call.conversation_id and (lead is None or lead.status is not LeadStatus.DO_NOT_CONTACT):
        _appointments(db, call, lead, customer)  # first: the person-wanted follow-up then sees it
    if lead is not None and assessment is not None and said:
        _learn(db, call, lead, customer, assessment, settings)
        _person_wanted(db, call, lead, customer, settings)
        _advance(db, call, lead, customer, assessment)
        lead.last_activity_at = max(filter(None, (lead.last_activity_at, call.ended_at)))
    logger.info("Call entered in the CRM", extra={"call_id": str(call.id), "activity_id": str(entry.id)})
    db.commit()
    return True


def enter_summary(db: Session, call_id: uuid.UUID) -> None:
    """Replace the plain summary by the checked one of the language model (Phase 7)."""
    call = db.scalars(select(Call).where(Call.id == call_id).with_for_update()).first()
    if call is None or call.conversation_id is None or call.crm_synced_at is None:
        return
    insights = db.scalar(select(LeadAssessment.insights).where(LeadAssessment.conversation_id == call.conversation_id))
    text = (insights or {}).get("summary")
    if not text:
        return
    call.summary = text
    entry = db.scalars(select(Activity).where(Activity.call_id == call.id, Activity.kind == ActivityKind.CALL)).first()
    if entry is not None:
        entry.data = {**entry.data, "summary": text}
    db.commit()


def apply_retention(db: Session, days: int) -> int:
    """Erase customers without contact for `days`, unless a follow-up is still open."""
    if days <= 0:
        return 0
    limit = datetime.now(UTC) - timedelta(days=days)
    ids = db.scalars(
        select(Customer.id).where(
            func.coalesce(Customer.last_interaction_at, Customer.created_at) < limit, Customer.updated_at < limit,
            ~exists().where(FollowUp.customer_id == Customer.id, FollowUp.status == FollowUpStatus.PENDING),
            ~exists().where(Call.customer_id == Customer.id, Call.ended_at.is_(None)),
            ~exists().where(Activity.customer_id == Customer.id, Activity.created_at >= limit),
        )
    ).all()
    for customer_id in ids:
        customer = db.get(Customer, customer_id, with_for_update=True)
        if customer is not None:
            erase_customer(db, customer)
            db.commit()
    # Transcripts of callers without a number belong to no customer.
    old = select(Call.conversation_id).where(
        Call.customer_id.is_(None), Call.crm_synced_at.is_not(None), Call.ended_at < limit, Call.conversation_id.is_not(None)
    )
    db.execute(delete(Conversation).where(Conversation.id.in_(old)).execution_options(synchronize_session=False))
    db.commit()
    return len(ids)


class CrmSync:
    """Runs the functions above from the (asynchronous) call service and in the background."""

    def __init__(self, settings: Settings, session_factory: Callable[[], Session]) -> None:
        self.settings = settings
        self._sessions = session_factory

    async def _run(self, fn: Callable[..., Any], *args: Any) -> Any:
        def run() -> Any:
            with self._sessions() as db:
                return fn(db, *args)

        return await anyio.to_thread.run_sync(run)

    async def call_ended(self, call_id: uuid.UUID) -> None:
        try:
            await self._run(enter_call, call_id, self.settings)
        except Exception:
            # The background pass tries again.
            logger.exception("The call could not be entered in the CRM", extra={"call_id": str(call_id)})

    async def summary_ready(self, call_id: uuid.UUID) -> None:
        try:
            await self._run(enter_summary, call_id)
        except Exception:
            logger.exception("The summary could not be entered in the CRM", extra={"call_id": str(call_id)})

    async def catch_up(self) -> int:
        """Enter finished calls that are still missing, oldest first."""

        def missing(db: Session) -> list[uuid.UUID]:
            if find_organization(db, self.settings) is None:
                return []
            # A short wait leaves calls that just ended to `call_ended`.
            ready = datetime.now(UTC) - timedelta(seconds=30)
            stmt = select(Call.id).where(Call.crm_synced_at.is_(None), Call.ended_at < ready).order_by(Call.ended_at)
            return list(db.scalars(stmt.limit(500)).all())

        ids = await self._run(missing)
        for call_id in ids:
            await self.call_ended(call_id)
            await self.summary_ready(call_id)
        return len(ids)

    async def run_forever(self) -> None:
        next_clean_up = 0.0
        while True:
            try:
                if count := await self.catch_up():
                    logger.info("Entered earlier calls in the CRM", extra={"calls": count})
                if asyncio.get_running_loop().time() >= next_clean_up:
                    next_clean_up = asyncio.get_running_loop().time() + 6 * 3600
                    if erased := await self._run(apply_retention, self.settings.crm_retention_days):
                        logger.info("Erased inactive customers", extra={"customers": erased})
            except Exception as exc:  # noqa: BLE001 - for example the database is restarting
                logger.warning("CRM background work failed: %s", type(exc).__name__)
            await asyncio.sleep(120)
