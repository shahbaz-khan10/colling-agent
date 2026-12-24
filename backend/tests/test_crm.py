"""Login, roles, customers, leads, follow-ups and the timeline (needs PostgreSQL)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from app.auth.passwords import hash_password, verify_password
from app.auth.service import LoginThrottle, TooManyAttemptsError
from app.core.config import get_settings
from app.crm.sync import apply_retention
from app.database.session import get_sessionmaker
from app.main import app
from app.models import (
    Activity,
    Call,
    CallDirection,
    CallStatus,
    Conversation,
    ConversationChannel,
    Customer,
    DoNotCall,
    FollowUp,
    Lead,
    LeadStatus,
    Organization,
    SalesOutcome,
    User,
    UserRole,
    UserSession,
)

pytestmark = pytest.mark.db

PASSWORD = secrets.token_urlsafe(12)
HASH = hash_password(PASSWORD)
API = "/api/v1/crm"


@dataclass
class Person:
    client: TestClient
    id: uuid.UUID
    email: str
    token: str = ""

    def login(self, password: str = PASSWORD, status: int = 200) -> dict[str, Any]:
        r = self.client.post("/api/v1/auth/login", json={"email": self.email, "password": password})
        assert r.status_code == status, r.text
        self.token = r.json().get("token", "")
        return r.json()  # type: ignore[no-any-return]

    def ask(self, method: str, path: str, status: int = 200, **kw: Any) -> Any:
        url = path if path.startswith("/api") else API + path
        r = self.client.request(method, url, headers={"Authorization": f"Bearer {self.token}"}, **kw)
        assert r.status_code == status, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    def get(self, path: str, code: int = 200, /, **params: Any) -> Any:
        return self.ask("GET", path, code, params=params)

    def post(self, path: str, body: dict[str, Any], status: int = 201) -> Any:
        return self.ask("POST", path, status, json=body)

    def put(self, path: str, body: dict[str, Any], status: int = 200) -> Any:
        return self.ask("PUT", path, status, json=body)


@dataclass
class Office:
    client: TestClient
    slug: str
    org: uuid.UUID
    owner: Person
    admin: Person
    rep: Person
    rep2: Person
    stranger: Person  # owner of another organization
    people: list[Person] = field(default_factory=list)

    def customer(self, **body: Any) -> dict[str, Any]:
        return self.admin.post("/customers", {"full_name": "Sara Khan", **body})  # type: ignore[no-any-return]

    def lead(self, customer: dict[str, Any], **body: Any) -> dict[str, Any]:
        return self.admin.post("/leads", {"customer_id": customer["id"], **body})  # type: ignore[no-any-return]


def number() -> str:
    return f"+92300{secrets.randbelow(9_000_000) + 1_000_000}"


@pytest.fixture
def office() -> Iterator[Office]:
    tag = uuid.uuid4().hex[:10]
    with get_sessionmaker()() as db:
        orgs = [Organization(id=uuid.uuid4(), name=f"Test {i}", slug=f"crm-{tag}-{i}", is_active=True) for i in (1, 2)]
        db.add_all(orgs)
        db.flush()
        roles = [("owner", UserRole.OWNER, 0), ("admin", UserRole.ADMIN, 0), ("rep", UserRole.MEMBER, 0), ("rep2", UserRole.MEMBER, 0), ("stranger", UserRole.OWNER, 1)]
        users = [
            User(
                id=uuid.uuid4(), organization_id=orgs[org].id, email=f"{name}-{tag}@example.com", full_name=name.title(),
                role=role, is_active=True, password_hash=HASH,
            )
            for name, role, org in roles
        ]
        db.add_all(users)
        db.commit()
        ids, slug = [o.id for o in orgs], orgs[0].slug
        people_data = [(u.id, u.email) for u in users]
    with TestClient(app) as client:
        people = [Person(client, i, e) for i, e in people_data]
        for p in people:
            p.login()
        yield Office(client, slug, ids[0], *people)
    with get_sessionmaker()() as db:
        leads = select(Lead.id).where(Lead.organization_id.in_(ids))
        db.execute(delete(SalesOutcome).where(SalesOutcome.lead_id.in_(leads)))
        db.execute(delete(Organization).where(Organization.id.in_(ids)))
        db.execute(delete(DoNotCall).where(DoNotCall.source == "erased"))
        db.commit()


# --- login and roles ---------------------------------------------------------------------------


def test_passwords_are_hashed_with_a_salt() -> None:
    assert PASSWORD not in HASH and hash_password(PASSWORD) != HASH
    assert verify_password(PASSWORD, HASH)
    assert not verify_password("wrong", HASH) and not verify_password(PASSWORD, None)


def test_every_crm_endpoint_needs_a_login(office: Office) -> None:
    some = uuid.uuid4()
    paths = [
        ("GET", "/customers"), ("POST", "/customers"), ("GET", f"/customers/{some}"), ("PUT", f"/customers/{some}"),
        ("DELETE", f"/customers/{some}"), ("GET", f"/customers/{some}/timeline"), ("POST", f"/customers/{some}/notes"),
        ("GET", "/leads"), ("POST", "/leads"), ("GET", f"/leads/{some}"), ("PUT", f"/leads/{some}"), ("GET", "/calls"),
        ("GET", f"/calls/{some}"), ("GET", "/followups"), ("POST", "/followups"), ("PUT", f"/followups/{some}"), ("GET", "/reminders"),
        ("GET", "/playbook"), ("POST", "/calls"), ("POST", f"/calls/{some}/hangup"),
    ]
    declared = {
        (method.upper(), path.removeprefix(API)) for path, ops in app.openapi()["paths"].items() if path.startswith(API) for method in ops
    }
    assert len(declared) == len(paths), "a new endpoint is missing in this test"
    for method, path in paths:
        for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic eDp5"}):
            r = office.client.request(method, API + path, json={}, headers=headers)
            assert r.status_code == 401, (method, path, r.text)
            assert r.json()["error"]["code"] == "not_signed_in"


def test_login_logout_and_deactivation(office: Office) -> None:
    wrong = office.rep.login("not the password", 401)
    unknown = office.client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "x"}).json()
    assert wrong["error"]["message"] == unknown["error"]["message"]  # does not reveal who has an account
    first = office.rep.login()
    assert "password" not in str(first["user"])
    with get_sessionmaker()() as db:
        assert office.rep.token not in [s.token_hash for s in db.scalars(select(UserSession)).all()]
    office.rep.ask("POST", "/api/v1/auth/logout", 204)
    office.rep.get("/customers", 401)
    office.rep.login()
    office.admin.ask("PATCH", f"/api/v1/auth/users/{office.rep.id}", json={"is_active": False})
    office.rep.get("/customers", 401)
    office.rep.login(status=401)


def test_expired_session_is_refused(office: Office) -> None:
    with get_sessionmaker()() as db:
        db.execute(update(UserSession).where(UserSession.user_id == office.rep.id).values(expires_at=datetime.now(UTC)))
        db.commit()
    office.rep.get("/customers", 401)


def test_login_attempts_are_limited() -> None:
    throttle = LoginThrottle(limit=3)
    for _ in range(3):
        throttle.check("a")
        throttle.failed("a")
    with pytest.raises(TooManyAttemptsError):
        throttle.check("a")
    throttle.check("b")


def test_only_the_right_roles_manage_users(office: Office) -> None:
    users = "/api/v1/auth/users"
    new = {"email": f"N-{uuid.uuid4().hex[:8]}@Example.com", "full_name": "New Rep", "password": PASSWORD}
    office.rep.ask("GET", users, 403)
    office.rep.post(users, new, 403)
    made = office.admin.post(users, new)
    assert made["role"] == "member" and made["email"] == new["email"].lower()
    office.admin.post(users, new, 409)
    office.admin.post(users, {**new, "email": "x@example.com", "role": "admin"}, 403)
    office.admin.post(users, {**new, "email": "x@example.com", "password": "short"}, 422)
    office.admin.ask("PATCH", f"{users}/{office.owner.id}", 403, json={"is_active": False})
    office.owner.ask("PATCH", f"{users}/{office.owner.id}", 409, json={"role": "member"})  # the last owner
    office.stranger.ask("PATCH", f"{users}/{office.rep.id}", 404, json={"is_active": False})
    changed = office.owner.ask("PATCH", f"{users}/{office.rep.id}", json={"role": "admin"})
    assert changed["role"] == "admin"


def test_changing_the_password_signs_out_other_sessions(office: Office) -> None:
    old = Person(office.client, office.rep.id, office.rep.email, office.rep.token)
    office.rep.login()
    fresh = secrets.token_urlsafe(12)
    office.rep.post("/api/v1/auth/password", {"current_password": "wrong", "new_password": fresh}, 403)
    office.rep.post("/api/v1/auth/password", {"current_password": PASSWORD, "new_password": fresh}, 204)
    office.rep.get("/customers")
    old.get("/customers", 401)
    office.rep.login(fresh)


# --- customers ------------------------------------------------------------------------------------


def test_create_read_and_update_a_customer(office: Office) -> None:
    c = office.customer(phone_number="0300 1234567", email=" Sara@Example.COM ", company="Khan Traders", source="Website")
    assert (c["phone_number"], c["email"]) == ("+923001234567", "sara@example.com")
    assert c["created_at"] and c["last_interaction_at"] is None and c["do_not_call"] is False
    changed = office.admin.put(f"/customers/{c['id']}", {"notes": "Prefers WhatsApp", "company": None})
    assert changed["notes"] == "Prefers WhatsApp" and changed["company"] is None
    assert changed["full_name"] == "Sara Khan" and changed["email"] == "sara@example.com"  # not sent, not changed
    assert office.admin.get(f"/customers/{c['id']}") == changed
    entry = office.admin.get(f"/customers/{c['id']}/timeline")["items"][0]
    assert entry["kind"] == "customer_updated" and "WhatsApp" not in str(entry)


@pytest.mark.parametrize(
    "body",
    [
        {}, {"full_name": "   "}, {"full_name": "A", "email": "not-an-email"}, {"full_name": "A", "phone_number": "12"},
        {"full_name": "A", "unknown_field": 1}, {"full_name": "A" * 201}, {"notes": "only a note"},
        {"full_name": "A", "assigned_to": "x"},
    ],
)
def test_invalid_customer_data_is_refused(office: Office, body: dict[str, Any]) -> None:
    office.admin.post("/customers", body, 422)


def test_a_customer_keeps_at_least_one_identity(office: Office) -> None:
    c = office.customer()
    office.admin.put(f"/customers/{c['id']}", {"full_name": None}, 422)
    assert office.admin.get(f"/customers/{c['id']}")["full_name"] == "Sara Khan"


def test_duplicates_are_found_in_every_spelling(office: Office) -> None:
    c = office.customer(phone_number="+923001234567", email="sara@example.com")
    for body in ({"phone_number": "0300-1234567"}, {"phone_number": "0092 300 1234567"}, {"email": "SARA@example.com"}):
        error = office.admin.post("/customers", {"full_name": "Other", **body}, 409)["error"]
        assert error["code"] == "duplicate_customer" and error["details"]["customer_id"] == c["id"]
    other = office.customer(full_name="Sara Khan")  # the same name alone is not a duplicate
    office.admin.put(f"/customers/{other['id']}", {"email": "sara@example.com"}, 409)
    office.admin.put(f"/customers/{c['id']}", {"email": "sara@example.com"})  # its own address
    office.stranger.post("/customers", {"full_name": "Sara", "phone_number": "+923001234567"})  # another organization


def test_duplicate_of_a_hidden_customer_does_not_reveal_it(office: Office) -> None:
    office.customer(phone_number="+923001234567", assigned_to=str(office.rep2.id))
    error = office.rep.post("/customers", {"full_name": "X", "phone_number": "+923001234567"}, 409)["error"]
    assert "customer_id" not in str(error)


def test_search_filter_and_pages(office: Office) -> None:
    sara = office.customer(phone_number="+923001234567", email="sara@example.com", source="Website")
    ali = office.customer(full_name="Ali_Raza 100%", company="Raza Ltd", source="Referral", assigned_to=str(office.rep.id))

    def found(**params: Any) -> list[str]:
        return [c["id"] for c in office.admin.get("/customers", **params)["items"]]

    assert found(q="sara") == found(q="0300 123") == found(q="EXAMPLE.com") == [sara["id"]]
    assert found(q="raza ltd") == found(q="i_r") == found(q="100%") == found(source="referral") == [ali["id"]]
    assert found(q="%") == [ali["id"]]  # not a wildcard
    assert found(assigned_to=str(office.rep.id)) == [ali["id"]] and found(unassigned=True) == [sara["id"]]
    assert found(sort="name") == [ali["id"], sara["id"]]
    assert found(q="nobody") == [] and found(inactive_days=1) == []
    page = office.admin.get("/customers", limit=1, offset=1, sort="name")
    assert page["total"] == 2 and [c["id"] for c in page["items"]] == [sara["id"]]
    office.admin.get("/customers", 422, limit=1000)


def test_who_sees_which_customer(office: Office) -> None:
    shared = office.customer(full_name="Shared")
    mine = office.customer(full_name="Mine", assigned_to=str(office.rep.id))
    other = office.customer(full_name="Other", assigned_to=str(office.rep2.id))

    def names(p: Person) -> set[str]:
        return {c["full_name"] for c in p.get("/customers")["items"]}

    assert names(office.rep) == {"Shared", "Mine"}
    assert names(office.owner) == {"Shared", "Mine", "Other"}
    assert names(office.stranger) == set()
    lead = office.lead(other)
    task = office.admin.post("/followups", {"customer_id": other["id"], "due_at": soon(), "assigned_to": str(office.rep2.id)})
    for person in (office.rep, office.stranger):
        person.get(f"/customers/{other['id']}", 404)
        person.put(f"/customers/{other['id']}", {"notes": "x"}, 404)
        person.get(f"/customers/{other['id']}/timeline", 404)
        person.post(f"/customers/{other['id']}/notes", {"text": "x"}, 404)
        person.get(f"/leads/{lead['id']}", 404)
        person.put(f"/leads/{lead['id']}", {"status": "lost"}, 404)
        person.post("/leads", {"customer_id": other["id"]}, 404)
        person.put(f"/followups/{task['id']}", {"status": "completed"}, 404)
        person.post("/followups", {"customer_id": other["id"], "due_at": soon()}, 404)
        assert person.get("/followups")["total"] == 0 and other["id"] not in str(person.get("/leads"))
    # A lead of someone else's customer opens that customer.
    office.admin.put(f"/leads/{lead['id']}", {"assigned_to": str(office.rep.id)})
    assert names(office.rep) == {"Shared", "Mine", "Other"}
    # Representatives take and give back work, but do not hand it to others.
    office.rep.put(f"/customers/{shared['id']}", {"assigned_to": str(office.rep2.id)}, 403)
    office.rep.put(f"/customers/{shared['id']}", {"assigned_to": str(office.rep.id)})
    office.rep.put(f"/customers/{mine['id']}", {"assigned_to": None})
    office.admin.put(f"/customers/{mine['id']}", {"assigned_to": str(office.stranger.id)}, 404)
    office.rep.ask("DELETE", f"/customers/{mine['id']}", 403)


# --- leads --------------------------------------------------------------------------------------------


def test_lead_with_details_and_status_changes(office: Office) -> None:
    c = office.customer(phone_number=number(), source="Website")
    lead = office.lead(
        c, requirements=["Noise cancelling"], budget_amount="15000", budget_currency="PKR", timeline="next month",
        assigned_to=str(office.rep.id),
    )
    assert lead["status"] == "new" and lead["source"] == "Website" and lead["score"] == 0
    assert lead["requirements"][0]["text"] == "Noise cancelling" and float(lead["budget_amount"]) == 15000
    for status in ("contacted", "interested", "qualified", "follow_up", "converted", "lost", "new"):
        assert office.rep.put(f"/leads/{lead['id']}", {"status": status})["status"] == status
    steps = office.rep.get(f"/customers/{c['id']}/timeline", kind="lead_status")["items"]
    assert [s["data"]["to"] for s in reversed(steps)] == ["contacted", "interested", "qualified", "follow_up", "converted", "lost", "new"]
    assert all(s["actor_id"] == str(office.rep.id) for s in steps)
    office.rep.put(f"/leads/{lead['id']}", {"status": "won"}, 422)
    office.rep.put(f"/leads/{lead['id']}", {"budget_currency": None}, 422)
    office.admin.post("/leads", {"customer_id": str(uuid.uuid4())}, 404)
    office.rep.put(f"/leads/{lead['id']}", {"product_id": str(uuid.uuid4())}, 404)


def test_a_purchase_is_counted_only_with_an_order(office: Office) -> None:
    lead = office.lead(office.customer())
    assert office.admin.put(f"/leads/{lead['id']}", {"status": "converted"})["orders"] == []
    ref = f"SO-{uuid.uuid4().hex[:8]}"
    assert office.admin.put(f"/leads/{lead['id']}", {"status": "converted", "order_reference": ref})["orders"] == [ref]
    other = office.lead(office.customer())
    office.admin.put(f"/leads/{other['id']}", {"status": "converted", "order_reference": ref}, 409)
    assert office.admin.get(f"/leads/{other['id']}")["status"] == "new"
    office.admin.put(f"/leads/{other['id']}", {"status": "lost", "order_reference": "X"}, 422)


def test_lead_filters(office: Office) -> None:
    sara, ali = office.customer(), office.customer(full_name="Ali")
    a, b = office.lead(sara, status="qualified"), office.lead(ali, assigned_to=str(office.rep.id))

    def found(**params: Any) -> list[str]:
        return [x["id"] for x in office.admin.get("/leads", **params)["items"]]

    assert found(status="qualified") == found(q="sara") == found(customer_id=sara["id"]) == found(unassigned=True) == [a["id"]]
    assert found(assigned_to=str(office.rep.id)) == [b["id"]] and found(min_score=50) == []
    office.admin.get("/leads", 422, status="nonsense")


def test_the_lead_follows_a_changed_number(office: Office) -> None:
    old, new = number(), number()
    c = office.customer(phone_number=old)
    lead = office.lead(c)
    office.admin.put(f"/customers/{c['id']}", {"phone_number": new})
    with get_sessionmaker()() as db:
        row = db.get(Lead, uuid.UUID(lead["id"]))
        assert row is not None and row.phone_number == new
        row.status = LeadStatus.DECLINED
        db.commit()
    office.admin.put(f"/customers/{c['id']}", {"phone_number": old})
    with get_sessionmaker()() as db:
        assert db.get(Lead, uuid.UUID(lead["id"])).phone_number == new  # type: ignore[union-attr]  # the refusal stays


# --- follow-ups -------------------------------------------------------------------------------------------


def soon(hours: float = 2) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).isoformat()


def test_follow_up_from_plan_to_done(office: Office) -> None:
    c = office.customer(assigned_to=str(office.rep.id))
    f = office.rep.post("/followups", {"customer_id": c["id"], "due_at": soon(), "notes": "Send the offer", "kind": "email"})
    assert f["status"] == "pending" and not f["overdue"] and f["assigned_to"] == str(office.rep.id)
    moved = office.rep.put(f"/followups/{f['id']}", {"due_at": soon(50)})
    assert moved["due_at"] > f["due_at"]
    done = office.rep.put(f"/followups/{f['id']}", {"status": "completed"})
    assert done["status"] == "completed" and done["closed_at"]
    assert office.rep.get(f"/customers/{c['id']}")["last_interaction_at"]
    office.rep.put(f"/followups/{f['id']}", {"notes": "x"}, 409)
    assert office.rep.put(f"/followups/{f['id']}", {"status": "pending"})["closed_at"] is None
    assert office.rep.put(f"/followups/{f['id']}", {"status": "cancelled"})["status"] == "cancelled"
    texts = [a["text"] for a in office.rep.get(f"/customers/{c['id']}/timeline", kind="follow_up")["items"]]
    assert texts[0] == "Follow-up cancelled" and texts[-1] == "Follow-up planned: email"


def test_overdue_follow_ups_and_reminders(office: Office) -> None:
    c = office.customer()
    late, near, far = (
        office.rep.post("/followups", {"customer_id": c["id"], "due_at": soon(h)}) for h in (1, 2, 100)
    )
    with get_sessionmaker()() as db:
        db.execute(
            update(FollowUp).where(FollowUp.id == uuid.UUID(late["id"])).values(due_at=datetime.now(UTC) - timedelta(hours=1))
        )
        db.commit()
    assert [f["id"] for f in office.rep.get("/followups", overdue=True)["items"]] == [late["id"]]
    assert [f["id"] for f in office.rep.get("/followups")["items"]] == [late["id"], near["id"], far["id"]]
    reminders = office.rep.get("/reminders")
    assert (reminders["overdue"], reminders["due_soon"]) == (1, 1) and reminders["items"][0]["overdue"]
    assert office.rep2.get("/reminders")["overdue"] == 0  # not their work
    office.rep.put(f"/followups/{late['id']}", {"status": "completed"})
    assert office.rep.get("/followups", overdue=True)["total"] == 0


def test_invalid_follow_ups(office: Office) -> None:
    c = office.customer(phone_number=number())
    base = {"customer_id": c["id"], "due_at": soon()}
    office.admin.post("/followups", {**base, "due_at": soon(-5)}, 422)
    office.admin.post("/followups", {**base, "due_at": "2099-01-01T10:00:00"}, 422)  # no time zone
    office.admin.post("/followups", {**base, "lead_id": office.lead(office.customer())["id"]}, 404)
    office.rep.post("/followups", {**base, "assigned_to": str(office.rep2.id)}, 403)
    with get_sessionmaker()() as db:
        db.add(DoNotCall(phone_number=c["phone_number"], source="api"))
        db.commit()
    try:
        assert office.admin.get(f"/customers/{c['id']}")["do_not_call"] is True
        office.admin.post("/followups", base, 409)
        office.admin.post("/followups", {**base, "kind": "email"})
    finally:
        with get_sessionmaker()() as db:
            db.execute(delete(DoNotCall).where(DoNotCall.phone_number == c["phone_number"]))
            db.commit()


# --- timeline and erasing ------------------------------------------------------------------------------------


def test_timeline_is_in_order_with_people(office: Office) -> None:
    c = office.customer()
    office.rep.post(f"/customers/{c['id']}/notes", {"text": "Likes blue"})
    met = datetime.now(UTC) - timedelta(days=3)
    office.rep.post(f"/customers/{c['id']}/notes", {"kind": "interaction", "text": "Met at the fair", "occurred_at": met.isoformat()})
    items = office.admin.get(f"/customers/{c['id']}/timeline")["items"]
    assert [i["kind"] for i in items] == ["note", "customer_created", "interaction"]
    assert items[0]["actor_id"] == str(office.rep.id)
    assert office.admin.get(f"/customers/{c['id']}")["last_interaction_at"].startswith(met.strftime("%Y-%m-%dT%H:%M"))
    for bad in ({"text": "  "}, {"text": "x", "occurred_at": soon()}, {"kind": "call", "text": "x"}):
        office.rep.post(f"/customers/{c['id']}/notes", bad, 422)


def finished_call(db: Any, office: Office, customer: dict[str, Any], *, days_ago: float = 0) -> tuple[uuid.UUID, uuid.UUID]:
    at = datetime.now(UTC) - timedelta(days=days_ago)
    talk = Conversation(id=uuid.uuid4(), channel=ConversationChannel.PHONE)
    db.add(talk)
    db.flush()
    call = Call(
        id=uuid.uuid4(), organization_id=office.org, provider="fake", direction=CallDirection.INBOUND, status=CallStatus.COMPLETED,
        phone_number=customer["phone_number"], customer_id=uuid.UUID(customer["id"]), conversation_id=talk.id, started_at=at,
        answered_at=at, ended_at=at, duration_s=5, summary="Private", crm_synced_at=at, recording_name="r", purpose="Private",
    )
    db.add(call)
    db.commit()
    return call.id, talk.id


def test_erasing_removes_personal_data_but_keeps_a_refusal(office: Office) -> None:
    c = office.customer(phone_number=number())
    lead = office.lead(c)
    with get_sessionmaker()() as db:
        call_id, talk_id = finished_call(db, office, c)
        db.execute(update(Lead).where(Lead.id == uuid.UUID(lead["id"])).values(status=LeadStatus.DECLINED))
        db.commit()
    office.admin.ask("DELETE", f"/customers/{c['id']}", 204)
    office.admin.get(f"/customers/{c['id']}", 404)
    with get_sessionmaker()() as db:
        call = db.get(Call, call_id)
        assert call is not None and call.phone_number == "erased" and call.summary is None and call.purpose is None
        assert call.recording_expires_at is not None and call.recording_expires_at <= datetime.now(UTC)
        assert db.get(Conversation, talk_id) is None and db.get(Lead, uuid.UUID(lead["id"])) is None
        assert db.scalar(select(DoNotCall.id).where(DoNotCall.phone_number == c["phone_number"]))


def test_retention_erases_only_inactive_customers(office: Office) -> None:
    old, busy, fresh = (office.customer(full_name=n, phone_number=number()) for n in ("Old", "Busy", "Fresh"))
    office.admin.post("/followups", {"customer_id": busy["id"], "due_at": soon()})
    long_ago = datetime.now(UTC) - timedelta(days=400)
    with get_sessionmaker()() as db:
        ids = [uuid.UUID(x["id"]) for x in (old, busy)]
        db.execute(update(Customer).where(Customer.id.in_(ids)).values(created_at=long_ago, updated_at=long_ago))
        db.execute(update(Activity).where(Activity.customer_id.in_(ids)).values(created_at=long_ago))
        db.commit()
        assert apply_retention(db, 0) == 0
        apply_retention(db, 365)
    assert {c["full_name"] for c in office.admin.get("/customers")["items"]} == {"Busy", "Fresh"}
    assert fresh["id"]


def test_phone_calls_are_not_public(office: Office) -> None:
    c = office.customer(phone_number=number())
    with get_sessionmaker()() as db:
        call_id, talk_id = finished_call(db, office, c)
    assert str(talk_id) not in office.client.get("/api/v1/ai/conversations?limit=100").text
    for method, path in (("GET", ""), ("GET", "/messages"), ("POST", "/reset"), ("DELETE", "")):
        assert office.client.request(method, f"/api/v1/ai/conversations/{talk_id}{path}").status_code == 404
    assert office.admin.get(f"/calls/{call_id}")["transcript"] == []
    office.stranger.get(f"/calls/{call_id}", 404)
    office.admin.put(f"/customers/{c['id']}", {"assigned_to": str(office.rep2.id)})
    office.rep.get(f"/calls/{call_id}", 404)
    assert office.rep.get("/calls")["total"] == 0 and office.rep2.get("/calls")["total"] == 1
    with get_sessionmaker()() as db:
        db.execute(delete(Conversation).where(Conversation.id == talk_id))
        db.commit()


def test_settings_have_safe_defaults() -> None:
    assert get_settings().crm_retention_days == 0 and get_settings().auth_session_hours <= 24
