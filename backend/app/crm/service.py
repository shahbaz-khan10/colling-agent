"""What users do in the CRM. Every function takes the signed-in user and only touches
records that this user may see:

- everyone works inside their own organization;
- owners and admins see everything there;
- a sales representative sees customers that are unassigned, assigned to them, or
  that have a lead or an open follow-up assigned to them.

A record that may not be seen answers "not found", so its existence is not revealed."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.service import ForbiddenError
from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.crm.schemas import (
    CallDetail,
    CallRead,
    CustomerCreate,
    CustomerRead,
    CustomerRef,
    CustomerUpdate,
    FollowUpCreate,
    FollowUpRead,
    FollowUpUpdate,
    LeadCreate,
    LeadDetail,
    LeadRead,
    LeadUpdate,
    NoteCreate,
    TranscriptLine,
)
from app.models import (
    Activity,
    ActivityKind,
    Call,
    Conversation,
    ConversationMessage,
    Customer,
    DoNotCall,
    FollowUp,
    FollowUpKind,
    FollowUpStatus,
    Lead,
    LeadAssessment,
    LeadStatus,
    MessageRole,
    OutcomeType,
    PipelineStatus,
    Product,
    SalesOutcome,
    User,
    UserRole,
)
from app.sales.review import CallReview, review_call
from app.telephony.numbers import InvalidPhoneNumberError, split_list, to_e164

logger = get_logger("app.crm")

ERASED = "erased"
_CLOSED = (PipelineStatus.CONVERTED, PipelineStatus.LOST)


class DuplicateCustomerError(ConflictError):
    code = "duplicate_customer"


class IncompleteError(AppError):
    status_code = 422
    code = "invalid_customer"


def is_admin(user: User) -> bool:
    return user.role in (UserRole.OWNER, UserRole.ADMIN)


def now() -> datetime:
    return datetime.now(UTC)


# --- access ---------------------------------------------------------------------------------


def visible(user: User) -> ColumnElement[bool]:
    """Customers this user may see."""
    mine = Customer.organization_id == user.organization_id
    if is_admin(user):
        return mine
    return and_(
        mine,
        or_(
            Customer.assigned_to.is_(None),
            Customer.assigned_to == user.id,
            exists().where(Lead.customer_id == Customer.id, Lead.assigned_to == user.id).correlate(Customer),
            exists().where(
                FollowUp.customer_id == Customer.id, FollowUp.assigned_to == user.id,
                FollowUp.status == FollowUpStatus.PENDING,
            ).correlate(Customer),
        ),
    )


def get_customer(db: Session, user: User, customer_id: uuid.UUID, *, lock: bool = False) -> Customer:
    stmt = select(Customer).where(Customer.id == customer_id, visible(user))
    row = db.scalars(stmt.with_for_update(of=Customer) if lock else stmt).first()
    if row is None:
        raise NotFoundError("This customer was not found.")
    return row


def get_lead(db: Session, user: User, lead_id: uuid.UUID, *, lock: bool = False) -> tuple[Lead, Customer]:
    stmt = select(Lead, Customer).join(Customer, Customer.id == Lead.customer_id).where(Lead.id == lead_id, visible(user))
    row = db.execute(stmt.with_for_update(of=Lead) if lock else stmt).first()
    if row is None:
        raise NotFoundError("This lead was not found.")
    return row[0], row[1]


def _assignee(db: Session, user: User, wanted: uuid.UUID | None, current: uuid.UUID | None) -> uuid.UUID | None:
    """Admins assign work to anyone; a representative can only take or give back their own."""
    if wanted == current:
        return current
    if not is_admin(user) and not (wanted in (user.id, None) and current in (user.id, None)):
        raise ForbiddenError("Only an admin can assign work to someone else.")
    if wanted is not None and not db.scalar(
        select(User.id).where(User.id == wanted, User.organization_id == user.organization_id, User.is_active.is_(True))
    ):
        raise NotFoundError("This user was not found.")
    return wanted


# --- timeline -----------------------------------------------------------------------------------


def log(
    db: Session, customer: Customer, kind: ActivityKind, text: str, *, actor: User | None = None, lead: Lead | None = None,
    at: datetime | None = None, **values: Any,
) -> Activity:
    entry = Activity(
        organization_id=customer.organization_id, customer_id=customer.id, kind=kind, text=text,
        actor_id=actor.id if actor else None, lead_id=lead.id if lead else None, occurred_at=at or now(), **values,
    )
    db.add(entry)
    if lead is not None:
        lead.last_activity_at = max(filter(None, (lead.last_activity_at, entry.occurred_at)))
    return entry


def timeline(
    db: Session, user: User, customer_id: uuid.UUID, *, kind: ActivityKind | None, lead_id: uuid.UUID | None,
    limit: int, offset: int,
) -> tuple[list[Activity], int]:
    get_customer(db, user, customer_id)
    stmt = select(Activity).where(Activity.customer_id == customer_id)
    if kind is not None:
        stmt = stmt.where(Activity.kind == kind)
    if lead_id is not None:
        stmt = stmt.where(Activity.lead_id == lead_id)
    rows = db.scalars(stmt.order_by(Activity.occurred_at.desc(), Activity.created_at.desc(), Activity.id).limit(limit).offset(offset))
    return list(rows.all()), _count(db, stmt)


def add_note(db: Session, user: User, customer_id: uuid.UUID, body: NoteCreate) -> Activity:
    customer = get_customer(db, user, customer_id)
    entry = log(db, customer, ActivityKind(body.kind), body.text, actor=user, at=body.occurred_at)
    if body.kind == "interaction":
        customer.last_interaction_at = max(filter(None, (customer.last_interaction_at, entry.occurred_at)))
    db.commit()
    return entry


def _count(db: Session, stmt: Select[Any]) -> int:
    return db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0


# --- customers -----------------------------------------------------------------------------------------


def _phone(value: str, settings: Settings) -> str:
    """Stored like in `calls`, so that calls find their customer."""
    if value in split_list(settings.telephony_test_extensions):
        return value
    number = to_e164(value, settings.telephony_default_region)
    if number is None:
        raise InvalidPhoneNumberError("This is not a valid phone number. Example: +923001234567.")
    return number


def _check_duplicate(db: Session, user: User, values: dict[str, Any], *, exclude: uuid.UUID | None = None) -> None:
    for key, label in (("phone_number", "phone number"), ("email", "e-mail address")):
        if not values.get(key):
            continue
        stmt = select(Customer.id).where(
            Customer.organization_id == user.organization_id, getattr(Customer, key) == values[key]
        )
        if exclude:
            stmt = stmt.where(Customer.id != exclude)
        if (other := db.scalar(stmt)) is not None:
            shown = db.scalar(select(Customer.id).where(Customer.id == other, visible(user)))
            raise DuplicateCustomerError(
                f"A customer with this {label} already exists.", details={"customer_id": str(shown)} if shown else None
            )


def _commit_unique(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "uq_customers_" in str(exc.orig):  # saved by someone else in the same moment
            raise DuplicateCustomerError("A customer with this phone number or e-mail address already exists.") from None
        raise


def create_customer(db: Session, user: User, body: CustomerCreate, settings: Settings) -> Customer:
    values = body.model_dump()
    if values["phone_number"]:
        values["phone_number"] = _phone(values["phone_number"], settings)
    _check_duplicate(db, user, values)
    values["assigned_to"] = _assignee(db, user, values["assigned_to"], None)
    customer = Customer(id=uuid.uuid4(), organization_id=user.organization_id, **values)
    db.add(customer)
    db.flush()
    log(db, customer, ActivityKind.CUSTOMER_CREATED, "Customer added", actor=user)
    _commit_unique(db)
    return customer


def update_customer(db: Session, user: User, customer_id: uuid.UUID, body: CustomerUpdate, settings: Settings) -> Customer:
    customer = get_customer(db, user, customer_id, lock=True)
    values = body.model_dump(exclude_unset=True)
    if values.get("phone_number"):
        values["phone_number"] = _phone(values["phone_number"], settings)
    if "assigned_to" in values:
        values["assigned_to"] = _assignee(db, user, values["assigned_to"], customer.assigned_to)
    changed = {k: v for k, v in values.items() if getattr(customer, k) != v}
    _check_duplicate(db, user, changed, exclude=customer.id)
    old_number = customer.phone_number
    for key, value in changed.items():
        setattr(customer, key, value)
    if "phone_number" in changed:
        _carry_number(db, customer, old_number)
    if not (customer.full_name or customer.phone_number or customer.email):
        db.rollback()
        raise IncompleteError("A customer needs at least a name, a phone number or an e-mail address.")
    if changed:
        # The names of the fields only: old personal data must not live on in the timeline.
        labels = ", ".join(k.replace("_", " ") for k in changed)
        log(db, customer, ActivityKind.CUSTOMER_UPDATED, f"Changed: {labels}", actor=user, data={"fields": list(changed)})
    _commit_unique(db)
    return customer


def read_customers(db: Session, customers: list[Customer]) -> list[CustomerRead]:
    numbers = [c.phone_number for c in customers if c.phone_number]
    blocked = set(db.scalars(select(DoNotCall.phone_number).where(DoNotCall.phone_number.in_(numbers))).all()) if numbers else set()
    out = []
    for c in customers:
        row = CustomerRead.model_validate(c)
        row.do_not_call = c.phone_number in blocked
        out.append(row)
    return out


def matches(q: str) -> ColumnElement[bool]:
    fields = [Customer.full_name, Customer.company, Customer.email]
    conditions = [f.icontains(q, autoescape=True) for f in fields]
    digits = re.sub(r"\D", "", q).lstrip("0")
    if len(digits) >= 3 and not re.search(r"[a-z@]", q, re.I):
        conditions.append(Customer.phone_number.contains(digits))  # "0300 123" finds +92300123...
    return or_(*conditions)


def list_customers(
    db: Session, user: User, *, q: str | None, source: str | None, assigned_to: uuid.UUID | None, unassigned: bool,
    inactive_days: int | None, sort: str, limit: int, offset: int,
) -> tuple[list[Customer], int]:
    stmt = select(Customer).where(visible(user))
    if q and q.strip():
        stmt = stmt.where(matches(q.strip()))
    if source:
        stmt = stmt.where(func.lower(Customer.source) == source.strip().lower())
    if unassigned:
        stmt = stmt.where(Customer.assigned_to.is_(None))
    elif assigned_to is not None:
        stmt = stmt.where(Customer.assigned_to == assigned_to)
    if inactive_days is not None:
        stmt = stmt.where(func.coalesce(Customer.last_interaction_at, Customer.created_at) < now() - timedelta(days=inactive_days))
    order = {
        "recent": (Customer.last_interaction_at.desc().nulls_last(), Customer.created_at.desc()),
        "name": (func.lower(Customer.full_name).asc().nulls_last(),),
        "created": (Customer.created_at.desc(),),
    }[sort]
    return list(db.scalars(stmt.order_by(*order, Customer.id).limit(limit).offset(offset)).all()), _count(db, stmt)


def _carry_number(db: Session, customer: Customer, old: str | None) -> None:
    """Calls find their lead by phone number (Phase 7): keep it in step with the customer's."""
    new = customer.phone_number
    mine = select(Lead).where(Lead.customer_id == customer.id)
    lead = db.scalars(mine.where(Lead.phone_number == old)).first() if old else None
    if lead is not None and lead.status in (LeadStatus.DECLINED, LeadStatus.DO_NOT_CONTACT):
        return  # a refusal stays with the number it was given for
    if lead is None:
        lead = db.scalars(
            mine.where(Lead.phone_number.is_(None)).order_by(Lead.pipeline_status.in_(_CLOSED), Lead.created_at.desc()).limit(1)
        ).first()
    if lead is None:
        return
    taken = new is not None and db.scalar(select(Lead.id).where(Lead.phone_number == new, Lead.id != lead.id))
    lead.phone_number = None if taken else new


def erase_customer(db: Session, customer: Customer) -> None:
    """Delete the customer and everything that identifies them; the caller commits.

    Kept without personal data: that calls took place, and confirmed order references.
    A refusal to be called is kept on the do-not-call list, otherwise erasing a customer
    would make it possible to call them again."""
    number = customer.phone_number
    of_calls, of_leads = Call.customer_id == customer.id, Lead.customer_id == customer.id
    if number:  # also what has not been entered in the CRM yet
        of_calls = or_(of_calls, and_(Call.customer_id.is_(None), Call.organization_id.is_(None), Call.phone_number == number))
        of_leads = or_(of_leads, and_(Lead.customer_id.is_(None), Lead.phone_number == number))
    calls = list(db.scalars(select(Call).where(of_calls).with_for_update()).all())
    if any(c.ended_at is None for c in calls):
        raise ConflictError("This customer is on the phone right now.")
    leads = list(db.scalars(select(Lead).where(of_leads)).all())
    refused = any(x.status in (LeadStatus.DECLINED, LeadStatus.DO_NOT_CONTACT) for x in leads)
    if refused and customer.phone_number and not db.scalar(
        select(DoNotCall.id).where(DoNotCall.phone_number == customer.phone_number)
    ):
        db.add(DoNotCall(phone_number=customer.phone_number, source="erased", reason="Declined before the data was erased"))
    conversations = [c.conversation_id for c in calls if c.conversation_id]
    conversations += db.scalars(
        select(LeadAssessment.conversation_id).where(LeadAssessment.lead_id.in_([x.id for x in leads]))
    ).all()
    for c in calls:
        c.phone_number, c.purpose, c.summary, c.handoff_reason, c.lead_id, c.customer_id = ERASED, None, None, None, None, None
        c.consent, c.crm_synced_at = {}, c.crm_synced_at or now()
        c.idempotency_key = None
        if c.recording_name:
            c.recording_expires_at = now()  # removed by the hourly recording clean-up
    db.flush()
    # A confirmed sale still counts in the figures of the organization.
    db.execute(
        update(SalesOutcome).where(SalesOutcome.lead_id.in_([x.id for x in leads])).values(organization_id=customer.organization_id)
    )
    db.execute(delete(Conversation).where(Conversation.id.in_(conversations)))  # with messages and events
    db.execute(delete(Lead).where(of_leads))
    db.execute(delete(Customer).where(Customer.id == customer.id))  # with follow-ups and timeline


def delete_customer(db: Session, user: User, customer_id: uuid.UUID) -> None:
    customer = get_customer(db, user, customer_id, lock=True)
    erase_customer(db, customer)
    db.commit()
    logger.info("Customer erased", extra={"customer_id": str(customer_id), "user_id": str(user.id)})


# --- leads ---------------------------------------------------------------------------------------------------

_LABEL = {s: s.value.replace("_", " ") for s in PipelineStatus}


def set_status(
    db: Session, lead: Lead, customer: Customer, status: PipelineStatus, *, reason: str | None = None,
    actor: User | None = None, at: datetime | None = None, call_id: uuid.UUID | None = None,
) -> None:
    if lead.pipeline_status is status:
        return
    text = f"Lead status: {_LABEL[lead.pipeline_status]} → {_LABEL[status]}"
    log(
        db, customer, ActivityKind.LEAD_STATUS, f"{text}. {reason}" if reason else text, actor=actor, lead=lead, at=at,
        call_id=call_id, data={"from": lead.pipeline_status.value, "to": status.value},
    )
    lead.pipeline_status = status


def _fill_lead(db: Session, user: User, lead: Lead, customer: Customer, body: LeadUpdate) -> list[str]:
    values = body.model_dump(exclude_unset=True, exclude={"status", "order_reference", "customer_id"})
    changed: list[str] = []
    if "requirements" in values:
        heard = [r for r in lead.requirements or [] if r.get("source") != "user"]
        mine = [{"text": t.strip(), "kind": "need", "source": "user", "replaced": False} for t in values.pop("requirements") or [] if t.strip()]
        if heard + mine != (lead.requirements or []):
            lead.requirements = heard + mine
            changed.append("requirements")
    if "product_id" in values:
        product = db.get(Product, values["product_id"]) if values["product_id"] else None
        if values["product_id"] and product is None:
            raise NotFoundError("This product was not found.")
        values["product_name"] = product.name if product else None
    if "assigned_to" in values:
        values["assigned_to"] = _assignee(db, user, values["assigned_to"], lead.assigned_to)
    for key, value in values.items():
        if getattr(lead, key) != value:
            setattr(lead, key, value)
            changed.append(key)
    if lead.budget_amount is not None and lead.budget_currency is None:
        raise IncompleteError("Give the currency of the budget, for example PKR.")
    manual = set(lead.manual_fields or [])
    for key in changed:
        if key in ("product_id", "budget_amount", "budget_currency", "timeline"):
            name = key.split("_")[0]
            # An emptied field may be filled by a call again.
            manual = manual - {name} if getattr(lead, key) is None else manual | {name}
    lead.manual_fields = sorted(manual)
    return [c for c in changed if c != "product_name"]


def _convert(db: Session, user: User, lead: Lead, reference: str) -> None:
    if db.scalar(select(SalesOutcome.id).where(SalesOutcome.type == OutcomeType.PURCHASE, SalesOutcome.reference == reference)):
        raise ConflictError("This order reference was already reported.")
    db.add(SalesOutcome(
        lead_id=lead.id, type=OutcomeType.PURCHASE, reference=reference, product_id=lead.product_id,
        reported_by=user.full_name, occurred_at=now(),
    ))
    if lead.status is not LeadStatus.DO_NOT_CONTACT:
        lead.status = LeadStatus.CONVERTED


def create_lead(db: Session, user: User, body: LeadCreate) -> Lead:
    customer = get_customer(db, user, body.customer_id, lock=True)
    # Calls look for a lead by phone number (Phase 7), so the first lead carries it.
    number = customer.phone_number
    if number and db.scalar(select(Lead.id).where(Lead.phone_number == number)):
        number = None
    lead = Lead(
        id=uuid.uuid4(), organization_id=user.organization_id, customer_id=customer.id, phone_number=number,
        name=customer.full_name, status=LeadStatus.NEW, pipeline_status=PipelineStatus.NEW, score=0,
        source=customer.source, requirements=[], objections=[], manual_fields=[],
    )
    db.add(lead)
    db.flush()
    _fill_lead(db, user, lead, customer, body)
    log(db, customer, ActivityKind.LEAD_CREATED, "Lead added", actor=user, lead=lead)
    if body.status is not None:
        if body.order_reference:
            _convert(db, user, lead, body.order_reference)
        set_status(db, lead, customer, body.status, actor=user)
    db.commit()
    return lead


def update_lead(db: Session, user: User, lead_id: uuid.UUID, body: LeadUpdate) -> Lead:
    lead, customer = get_lead(db, user, lead_id, lock=True)
    changed = _fill_lead(db, user, lead, customer, body)
    if changed:
        labels = ", ".join(c.replace("_", " ") for c in changed)
        log(db, customer, ActivityKind.LEAD_UPDATED, f"Lead changed: {labels}", actor=user, lead=lead, data={"fields": changed})
    if body.status is not None:
        if body.order_reference:
            _convert(db, user, lead, body.order_reference)
        set_status(
            db, lead, customer, body.status, actor=user,
            reason=f"Order {body.order_reference}" if body.order_reference else None,
        )
        # From now on calls only change the status when the customer says something clearly new.
        lead.manual_fields = sorted({*(lead.manual_fields or []), "status"})
    db.commit()
    return lead


def read_lead(lead: Lead, customer: Customer) -> LeadRead:
    return LeadRead(
        id=lead.id, customer=CustomerRef.model_validate(customer), status=lead.pipeline_status, assessment=lead.status,
        score=lead.score, source=lead.source, product_id=lead.product_id, product_name=lead.product_name,
        requirements=lead.requirements or [], objections=lead.objections or [], budget_amount=lead.budget_amount,
        budget_currency=lead.budget_currency, timeline=lead.timeline, buying_intent=lead.buying_intent,
        assigned_to=lead.assigned_to, wants_person=lead.follow_up_required, last_activity_at=lead.last_activity_at,
        created_at=lead.created_at,
    )


def lead_detail(db: Session, user: User, lead_id: uuid.UUID) -> LeadDetail:
    lead, customer = get_lead(db, user, lead_id)
    latest = db.scalars(
        select(LeadAssessment).where(LeadAssessment.lead_id == lead.id)
        .order_by(LeadAssessment.last_message_at.desc().nulls_last()).limit(1)
    ).first()
    summary = db.scalar(
        select(Call.summary).where(Call.lead_id == lead.id, Call.summary.is_not(None)).order_by(Call.started_at.desc()).limit(1)
    )
    orders = db.scalars(
        select(SalesOutcome.reference).where(SalesOutcome.lead_id == lead.id, SalesOutcome.type == OutcomeType.PURCHASE)
    ).all()
    return LeadDetail(
        **read_lead(lead, customer).model_dump(), score_factors=latest.factors if latest else [], summary=summary,
        orders=[o for o in orders if o],
    )


def list_leads(
    db: Session, user: User, *, q: str | None, status: PipelineStatus | None, customer_id: uuid.UUID | None,
    assigned_to: uuid.UUID | None, unassigned: bool, min_score: int | None, product_id: uuid.UUID | None,
    limit: int, offset: int,
) -> tuple[list[tuple[Lead, Customer]], int]:
    stmt = select(Lead, Customer).join(Customer, Customer.id == Lead.customer_id).where(visible(user))
    if q and q.strip():
        stmt = stmt.where(or_(matches(q.strip()), Lead.product_name.icontains(q.strip(), autoescape=True)))
    for column, value in (
        (Lead.pipeline_status, status), (Lead.customer_id, customer_id), (Lead.product_id, product_id),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    if unassigned:
        stmt = stmt.where(Lead.assigned_to.is_(None))
    elif assigned_to is not None:
        stmt = stmt.where(Lead.assigned_to == assigned_to)
    if min_score is not None:
        stmt = stmt.where(Lead.score >= min_score)
    ids = stmt.with_only_columns(Lead.id)
    order = (Lead.last_activity_at.desc().nulls_last(), Lead.created_at.desc(), Lead.id)
    rows = db.execute(stmt.order_by(*order).limit(limit).offset(offset)).all()
    return [(r[0], r[1]) for r in rows], _count(db, ids)


# --- calls --------------------------------------------------------------------------------------------------------


def _calls(user: User) -> Select[Any]:
    stmt = select(Call, Customer).outerjoin(Customer, Customer.id == Call.customer_id)
    if is_admin(user):
        # Calls without a customer (hidden number, erased) are only for admins.
        return stmt.where(or_(visible(user), and_(Call.customer_id.is_(None), Call.organization_id == user.organization_id)))
    return stmt.where(visible(user))


def read_call(call: Call, customer: Customer | None) -> CallRead:
    return CallRead(
        id=call.id, customer=CustomerRef.model_validate(customer) if customer else None, lead_id=call.lead_id,
        phone_number=call.phone_number, direction=call.direction, status=call.status, outcome=call.result,
        started_at=call.started_at, ended_at=call.ended_at, duration_s=call.duration_s, summary=call.summary,
        handoff_status=call.handoff_status, handoff_reason=call.handoff_reason,
    )


def list_calls(
    db: Session, user: User, *, q: str | None, customer_id: uuid.UUID | None, lead_id: uuid.UUID | None, direction: Any,
    status: Any, since: datetime | None, until: datetime | None, limit: int, offset: int,
) -> tuple[list[CallRead], int]:
    stmt = _calls(user)
    if q and q.strip():
        stmt = stmt.where(matches(q.strip()))
    for column, value in (
        (Call.customer_id, customer_id), (Call.lead_id, lead_id), (Call.direction, direction), (Call.status, status),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    if since is not None:
        stmt = stmt.where(Call.started_at >= since)
    if until is not None:
        stmt = stmt.where(Call.started_at < until)
    rows = db.execute(stmt.order_by(Call.started_at.desc(), Call.id).limit(limit).offset(offset)).all()
    return [read_call(r[0], r[1]) for r in rows], _count(db, stmt.with_only_columns(Call.id))


def call_detail(db: Session, user: User, call_id: uuid.UUID) -> CallDetail:
    row = db.execute(_calls(user).where(Call.id == call_id)).first()
    if row is None:
        raise NotFoundError("This call was not found.")
    messages = db.scalars(
        select(ConversationMessage).where(ConversationMessage.conversation_id == row[0].conversation_id)
        .order_by(ConversationMessage.sequence)
    ).all() if row[0].conversation_id else []
    return CallDetail(
        **read_call(row[0], row[1]).model_dump(),
        review=_review(db, row[0], row[1], messages),
        transcript=[
            TranscriptLine(role="customer" if m.role is MessageRole.USER else "agent", text=m.content, at=m.created_at)
            for m in messages
        ],
    )


def _review(db: Session, call: Call, customer: Customer | None, messages: Sequence[ConversationMessage]) -> CallReview | None:
    """How the AI did on this call, and the notes for the sales team: need, budget, objections, outcome, next step."""
    from app.knowledge.facts import spoken_money
    from app.models.appointment import Appointment

    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    need = [str(r.get("text") or r.get("quote")) for r in (lead.requirements or []) if not r.get("replaced") and (r.get("text") or r.get("quote"))][-5:] if lead else []
    budget = None
    if lead is not None and lead.budget_amount is not None:
        budget = spoken_money(lead.budget_amount, lead.budget_currency) or f"{lead.budget_amount:,.0f} {lead.budget_currency or ''}".strip()
    objections = [str(o.get("type", "")).replace("_", " ") for o in (lead.objections or [])] if lead else []
    step = None
    if call.conversation_id:
        appt = db.scalars(select(Appointment).where(Appointment.conversation_id == call.conversation_id).order_by(Appointment.created_at.desc())).first()
        if appt is not None:
            what = appt.label or ("call back" if appt.kind == "callback" else "visit")
            step = f"{what} {appt.when_text} ({appt.status})"
    name = (customer.full_name if customer else None) or (lead.name if lead else None)
    return review_call(messages, customer_name=name, outcome=call.result, need=need, budget=budget, objections=objections, next_step=step)


# --- follow-ups -------------------------------------------------------------------------------------------------------


def read_follow_up(row: FollowUp, customer: Customer) -> FollowUpRead:
    return FollowUpRead(
        id=row.id, customer=CustomerRef.model_validate(customer), lead_id=row.lead_id, kind=row.kind, status=row.status,
        due_at=row.due_at, overdue=row.status is FollowUpStatus.PENDING and row.due_at < now(), notes=row.notes,
        assigned_to=row.assigned_to, automatic=row.automatic, closed_at=row.closed_at, created_at=row.created_at,
    )


def _check_callable(db: Session, customer: Customer, kind: FollowUpKind) -> None:
    if kind is FollowUpKind.CALL and customer.phone_number and db.scalar(
        select(DoNotCall.id).where(DoNotCall.phone_number == customer.phone_number)
    ):
        raise ConflictError("This customer asked not to be called. Choose another kind of follow-up.")


def _check_due(due_at: datetime) -> None:
    if due_at < now() - timedelta(minutes=5):
        raise IncompleteError("The follow-up time is in the past.")


def _when(due_at: datetime) -> str:
    return due_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def create_follow_up(db: Session, user: User, body: FollowUpCreate) -> tuple[FollowUp, Customer]:
    customer = get_customer(db, user, body.customer_id)
    lead = None
    if body.lead_id is not None:
        lead, owner = get_lead(db, user, body.lead_id)
        if owner.id != customer.id:
            raise NotFoundError("This lead was not found.")
    _check_due(body.due_at)
    _check_callable(db, customer, body.kind)
    row = FollowUp(
        id=uuid.uuid4(), organization_id=user.organization_id, customer_id=customer.id, lead_id=body.lead_id, kind=body.kind,
        status=FollowUpStatus.PENDING, due_at=body.due_at, notes=body.notes, automatic=False, created_by=user.id,
        assigned_to=_assignee(db, user, body.assigned_to or user.id, None),
    )
    db.add(row)
    db.flush()
    log(
        db, customer, ActivityKind.FOLLOW_UP, f"Follow-up planned: {body.kind.value}", actor=user, lead=lead,
        follow_up_id=row.id, data={"due_at": body.due_at.isoformat(), "status": "pending"},
    )
    db.commit()
    return row, customer


def get_follow_up(db: Session, user: User, follow_up_id: uuid.UUID, *, lock: bool = False) -> tuple[FollowUp, Customer]:
    stmt = select(FollowUp, Customer).join(Customer, Customer.id == FollowUp.customer_id).where(
        FollowUp.id == follow_up_id, visible(user)
    )
    row = db.execute(stmt.with_for_update(of=FollowUp) if lock else stmt).first()
    if row is None:
        raise NotFoundError("This follow-up was not found.")
    return row[0], row[1]


def update_follow_up(db: Session, user: User, follow_up_id: uuid.UUID, body: FollowUpUpdate) -> tuple[FollowUp, Customer]:
    row, customer = get_follow_up(db, user, follow_up_id, lock=True)
    values = body.model_dump(exclude_unset=True)
    for key in ("kind", "due_at", "status"):
        if key in values and values[key] is None:
            values.pop(key)
    status = values.pop("status", row.status)
    if row.status is not FollowUpStatus.PENDING and status is row.status and values:
        raise ConflictError("This follow-up is closed. Open it again to change it.")
    if "due_at" in values and values["due_at"] != row.due_at:
        _check_due(values["due_at"])
    if status is FollowUpStatus.PENDING:
        _check_callable(db, customer, values.get("kind", row.kind))
    if "assigned_to" in values:
        values["assigned_to"] = _assignee(db, user, values["assigned_to"], row.assigned_to)
    changed = [k for k, v in values.items() if getattr(row, k) != v]
    for key in changed:
        setattr(row, key, values[key])
    lead = db.get(Lead, row.lead_id) if row.lead_id else None
    text = None
    if status is not row.status:
        row.status = status
        row.closed_at = None if status is FollowUpStatus.PENDING else now()
        text = {"pending": "Follow-up opened again", "completed": "Follow-up completed", "cancelled": "Follow-up cancelled"}[status.value]
        if status is FollowUpStatus.COMPLETED:
            customer.last_interaction_at = now()
        if status is not FollowUpStatus.PENDING and row.automatic and lead is not None:
            # The request for a person was dealt with (Phase 7 keeps this mark).
            lead.follow_up_resolved_at, lead.follow_up_required, lead.follow_up_reason = now(), False, None
    elif changed:
        text = f"Follow-up moved to {_when(row.due_at)}" if "due_at" in changed else "Follow-up changed"
    if text:
        log(
            db, customer, ActivityKind.FOLLOW_UP, text, actor=user, lead=lead, follow_up_id=row.id,
            data={"due_at": row.due_at.isoformat(), "status": row.status.value},
        )
    db.commit()
    return row, customer


def list_follow_ups(
    db: Session, user: User, *, status: FollowUpStatus | None, overdue: bool | None, customer_id: uuid.UUID | None,
    lead_id: uuid.UUID | None, assigned_to: uuid.UUID | None, due_before: datetime | None, q: str | None,
    limit: int, offset: int,
) -> tuple[list[FollowUpRead], int]:
    stmt = select(FollowUp, Customer).join(Customer, Customer.id == FollowUp.customer_id).where(visible(user))
    if status is not None:
        stmt = stmt.where(FollowUp.status == status)
    late = and_(FollowUp.status == FollowUpStatus.PENDING, FollowUp.due_at < now())
    if overdue is not None:
        stmt = stmt.where(late if overdue else ~late)
    for column, value in (
        (FollowUp.customer_id, customer_id), (FollowUp.lead_id, lead_id), (FollowUp.assigned_to, assigned_to),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    if due_before is not None:
        stmt = stmt.where(FollowUp.due_at < due_before)
    if q and q.strip():
        stmt = stmt.where(or_(matches(q.strip()), FollowUp.notes.icontains(q.strip(), autoescape=True)))
    pending_first = (FollowUp.status != FollowUpStatus.PENDING).asc()
    rows = db.execute(stmt.order_by(pending_first, FollowUp.due_at, FollowUp.id).limit(limit).offset(offset)).all()
    return [read_follow_up(r[0], r[1]) for r in rows], _count(db, stmt.with_only_columns(FollowUp.id))


def reminders(db: Session, user: User) -> tuple[int, int, list[FollowUpRead]]:
    """Open follow-ups of this user, and those nobody has taken yet."""
    soon = now() + timedelta(hours=24)
    stmt = select(FollowUp, Customer).join(Customer, Customer.id == FollowUp.customer_id).where(
        visible(user), FollowUp.status == FollowUpStatus.PENDING, FollowUp.due_at < soon,
        or_(FollowUp.assigned_to == user.id, FollowUp.assigned_to.is_(None)),
    )
    total = _count(db, stmt.with_only_columns(FollowUp.id))
    late = _count(db, stmt.where(FollowUp.due_at < now()).with_only_columns(FollowUp.id))
    rows = db.execute(stmt.order_by(FollowUp.due_at, FollowUp.id).limit(20)).all()
    return late, total - late, [read_follow_up(r[0], r[1]) for r in rows]
