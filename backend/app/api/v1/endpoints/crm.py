"""Customers, leads, call history, follow-ups and the timeline (Phase 9).

Every endpoint needs a signed-in user; `app/crm/service.py` decides what that user sees."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.auth.deps import Admin, CurrentUser, Db, current_user
from app.core.config import Settings, get_settings
from app.crm import service
from app.crm.schemas import (
    ActivityRead,
    CallDetail,
    CallList,
    CustomerCreate,
    CustomerList,
    CustomerRead,
    CustomerUpdate,
    FollowUpCreate,
    FollowUpList,
    FollowUpRead,
    FollowUpUpdate,
    LeadCreate,
    LeadDetail,
    LeadList,
    LeadUpdate,
    NoteCreate,
    Reminders,
    Timeline,
)
from app.models import ActivityKind, CallDirection, CallStatus, FollowUpStatus, PipelineStatus


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/crm", tags=["crm"], dependencies=[Depends(current_user), Depends(_private)])

SettingsDep = Annotated[Settings, Depends(get_settings)]
Search = Annotated[str | None, Query(max_length=200, description="Name, company, e-mail address or phone number")]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


# --- customers --------------------------------------------------------------------------


@router.post(
    "/customers", response_model=CustomerRead, status_code=201, summary="Add a customer",
    responses={409: {"description": "Someone with this phone number or e-mail address exists"}},
)
def create_customer(body: CustomerCreate, db: Db, user: CurrentUser, settings: SettingsDep) -> CustomerRead:
    return service.read_customers(db, [service.create_customer(db, user, body, settings)])[0]


@router.get("/customers", response_model=CustomerList, summary="Search and filter customers")
def list_customers(
    db: Db, user: CurrentUser, q: Search = None,
    source: Annotated[str | None, Query(max_length=100)] = None,
    assigned_to: uuid.UUID | None = None, unassigned: bool = False,
    inactive_days: Annotated[int | None, Query(ge=1, le=36500, description="No contact for at least this many days")] = None,
    sort: Literal["recent", "name", "created"] = "recent", limit: Limit = 25, offset: Offset = 0,
) -> CustomerList:
    items, total = service.list_customers(
        db, user, q=q, source=source, assigned_to=assigned_to, unassigned=unassigned, inactive_days=inactive_days,
        sort=sort, limit=limit, offset=offset,
    )
    return CustomerList(items=service.read_customers(db, items), total=total)


@router.get("/customers/{customer_id}", response_model=CustomerRead, summary="One customer")
def get_customer(customer_id: uuid.UUID, db: Db, user: CurrentUser) -> CustomerRead:
    return service.read_customers(db, [service.get_customer(db, user, customer_id)])[0]


@router.put("/customers/{customer_id}", response_model=CustomerRead, summary="Change the given fields of a customer")
def update_customer(
    customer_id: uuid.UUID, body: CustomerUpdate, db: Db, user: CurrentUser, settings: SettingsDep
) -> CustomerRead:
    return service.read_customers(db, [service.update_customer(db, user, customer_id, body, settings)])[0]


@router.delete(
    "/customers/{customer_id}", status_code=204,
    summary="Erase a customer with leads, follow-ups, transcripts and recordings (admin)",
)
def delete_customer(customer_id: uuid.UUID, db: Db, admin: Admin) -> Response:
    service.delete_customer(db, admin, customer_id)
    return Response(status_code=204)


@router.get("/customers/{customer_id}/timeline", response_model=Timeline, summary="Everything that happened, newest first")
def get_timeline(
    customer_id: uuid.UUID, db: Db, user: CurrentUser, kind: ActivityKind | None = None, lead_id: uuid.UUID | None = None,
    limit: Limit = 25, offset: Offset = 0,
) -> Timeline:
    items, total = service.timeline(db, user, customer_id, kind=kind, lead_id=lead_id, limit=limit, offset=offset)
    return Timeline(items=[ActivityRead.model_validate(a) for a in items], total=total)


@router.post(
    "/customers/{customer_id}/notes", response_model=ActivityRead, status_code=201,
    summary="Add a note, or record that you were in contact",
)
def add_note(customer_id: uuid.UUID, body: NoteCreate, db: Db, user: CurrentUser) -> ActivityRead:
    return ActivityRead.model_validate(service.add_note(db, user, customer_id, body))


# --- leads ----------------------------------------------------------------------------------


@router.post("/leads", response_model=LeadDetail, status_code=201, summary="Add a lead for a customer")
def create_lead(body: LeadCreate, db: Db, user: CurrentUser) -> LeadDetail:
    return service.lead_detail(db, user, service.create_lead(db, user, body).id)


@router.get("/leads", response_model=LeadList, summary="Search and filter leads")
def list_leads(
    db: Db, user: CurrentUser, q: Search = None, status: PipelineStatus | None = None, customer_id: uuid.UUID | None = None,
    assigned_to: uuid.UUID | None = None, unassigned: bool = False, product_id: uuid.UUID | None = None,
    min_score: Annotated[int | None, Query(ge=0, le=100)] = None, limit: Limit = 25, offset: Offset = 0,
) -> LeadList:
    rows, total = service.list_leads(
        db, user, q=q, status=status, customer_id=customer_id, assigned_to=assigned_to, unassigned=unassigned,
        min_score=min_score, product_id=product_id, limit=limit, offset=offset,
    )
    return LeadList(items=[service.read_lead(lead, customer) for lead, customer in rows], total=total)


@router.get("/leads/{lead_id}", response_model=LeadDetail, summary="One lead with the reasons for its score")
def get_lead(lead_id: uuid.UUID, db: Db, user: CurrentUser) -> LeadDetail:
    return service.lead_detail(db, user, lead_id)


@router.put("/leads/{lead_id}", response_model=LeadDetail, summary="Change the status or other given fields")
def update_lead(lead_id: uuid.UUID, body: LeadUpdate, db: Db, user: CurrentUser) -> LeadDetail:
    service.update_lead(db, user, lead_id, body)
    return service.lead_detail(db, user, lead_id)


# --- calls ------------------------------------------------------------------------------------


@router.get("/calls", response_model=CallList, summary="Call history")
def list_calls(
    db: Db, user: CurrentUser, q: Search = None, customer_id: uuid.UUID | None = None, lead_id: uuid.UUID | None = None,
    direction: CallDirection | None = None, status: CallStatus | None = None, since: datetime | None = None,
    until: datetime | None = None, limit: Limit = 25, offset: Offset = 0,
) -> CallList:
    items, total = service.list_calls(
        db, user, q=q, customer_id=customer_id, lead_id=lead_id, direction=direction, status=status, since=since,
        until=until, limit=limit, offset=offset,
    )
    return CallList(items=items, total=total)


@router.get("/calls/{call_id}", response_model=CallDetail, summary="One call with what was said")
def get_call(call_id: uuid.UUID, db: Db, user: CurrentUser) -> CallDetail:
    return service.call_detail(db, user, call_id)


# --- follow-ups --------------------------------------------------------------------------------


@router.post("/followups", response_model=FollowUpRead, status_code=201, summary="Plan a follow-up (a task for a person)")
def create_follow_up(body: FollowUpCreate, db: Db, user: CurrentUser) -> FollowUpRead:
    return service.read_follow_up(*service.create_follow_up(db, user, body))


@router.get("/followups", response_model=FollowUpList, summary="Follow-ups: open ones first, by due time")
def list_follow_ups(
    db: Db, user: CurrentUser, status: FollowUpStatus | None = None, overdue: bool | None = None,
    customer_id: uuid.UUID | None = None, lead_id: uuid.UUID | None = None, assigned_to: uuid.UUID | None = None,
    due_before: datetime | None = None, q: Search = None, limit: Limit = 25, offset: Offset = 0,
) -> FollowUpList:
    items, total = service.list_follow_ups(
        db, user, status=status, overdue=overdue, customer_id=customer_id, lead_id=lead_id, assigned_to=assigned_to,
        due_before=due_before, q=q, limit=limit, offset=offset,
    )
    return FollowUpList(items=items, total=total)


@router.put("/followups/{follow_up_id}", response_model=FollowUpRead, summary="Move, complete, cancel or reopen a follow-up")
def update_follow_up(follow_up_id: uuid.UUID, body: FollowUpUpdate, db: Db, user: CurrentUser) -> FollowUpRead:
    return service.read_follow_up(*service.update_follow_up(db, user, follow_up_id, body))


@router.get("/reminders", response_model=Reminders, summary="Your follow-ups that are overdue or due within 24 hours")
def get_reminders(db: Db, user: CurrentUser) -> Reminders:
    overdue, soon, items = service.reminders(db, user)
    return Reminders(overdue=overdue, due_soon=soon, items=items)
