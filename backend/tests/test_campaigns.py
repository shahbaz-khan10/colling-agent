"""Campaigns: product, audience, sales strategy and leads; calls only by a person, only when active."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import delete

from app.campaigns import service as campaigns
from app.database.session import get_sessionmaker
from app.models import Campaign, DoNotCall, Organization, Product
from tests.test_crm import Office, number, office  # noqa: F401
from tests.test_telephony_calls import NUMBER, Install, phones  # noqa: F401

pytestmark = pytest.mark.db
API = "/api/v1/campaigns"


@pytest.fixture
def laptop(office: Office) -> Iterator[str]:  # noqa: F811
    pid = uuid.uuid4()
    with get_sessionmaker()() as db:
        db.add(Product(id=pid, organization_id=office.org, name=f"Camp {pid.hex[:6]} Laptop", name_key=f"camp {pid.hex[:6]} laptop",
                       category="Laptops", description="A 14-inch laptop."))
        db.commit()
    yield str(pid)
    with get_sessionmaker()() as db:
        db.execute(delete(Product).where(Product.id == pid))
        db.commit()


def test_campaigns_need_a_login(office: Office) -> None:  # noqa: F811
    assert office.client.get(API).status_code == 401
    assert office.client.post(API, json={"name": "X"}).status_code == 401


def test_a_campaign_takes_its_strategy_from_the_product(office: Office, laptop: str) -> None:  # noqa: F811
    c = office.admin.post(API, {"name": "Back to university", "product_id": laptop, "audience": "University students in Lahore"})
    assert c["status"] == "draft" and c["strategy"]["id"] == "computers" and c["strategy_auto"]
    assert c["strategy"]["visit"] == "store visit" and c["purpose"].startswith("To tell them about the Camp")
    changed = office.admin.ask("PATCH", f"{API}/{c['id']}", json={"strategy_id": "software", "status": "active"})
    assert changed["strategy"]["id"] == "software" and not changed["strategy_auto"] and changed["status"] == "active"
    assert office.admin.ask("PATCH", f"{API}/{c['id']}", 422, json={"strategy_id": "nonsense"})["error"]["code"] == "invalid_campaign"
    names = {s["id"] for s in office.admin.get(f"{API}/strategies")}
    assert {"vehicles", "computers", "software", "property", "courses", "services", "general"} <= names


def test_campaigns_stay_inside_the_organization(office: Office, laptop: str) -> None:  # noqa: F811
    c = office.admin.post(API, {"name": "Private campaign", "product_id": laptop})
    assert office.stranger.get(API) == []
    office.stranger.get(f"{API}/{c['id']}", 404)
    office.stranger.ask("DELETE", f"{API}/{c['id']}", 404)


def test_leads_are_added_once_and_opt_outs_are_marked(office: Office, laptop: str) -> None:  # noqa: F811
    a = office.lead(office.customer(phone_number=number()))
    blocked_phone = number()
    b = office.lead(office.customer(phone_number=blocked_phone))
    with get_sessionmaker()() as db:
        db.add(DoNotCall(phone_number=blocked_phone, source="api", reason="test"))
        db.commit()
    try:
        c = office.admin.post(API, {"name": "Laptops", "product_id": laptop})
        r = office.admin.post(f"{API}/{c['id']}/leads", {"lead_ids": [a["id"], b["id"], a["id"]]}, 200)
        assert r["leads"] == 2 and r["callable"] == 1
        flags = {x["id"]: x["do_not_call"] for x in r["lead_list"]}
        assert flags == {a["id"]: False, b["id"]: True}
        again = office.admin.post(f"{API}/{c['id']}/leads", {"lead_ids": [a["id"]]}, 200)
        assert again["leads"] == 2  # no duplicates
        office.admin.post(f"{API}/{c['id']}/leads", {"lead_ids": [str(uuid.uuid4())]}, 422)
        left = office.admin.ask("DELETE", f"{API}/{c['id']}/leads/{b['id']}")
        assert left["leads"] == 1
        office.admin.ask("DELETE", f"{API}/{c['id']}", 204)
        assert office.admin.get(f"/leads/{a['id']}")["id"] == a["id"]  # deleting a campaign keeps its leads
    finally:
        with get_sessionmaker()() as db:
            db.execute(delete(DoNotCall).where(DoNotCall.phone_number == blocked_phone))
            db.commit()


# --- calls -------------------------------------------------------------------------------------


def _campaign(status: str, strategy: str | None = "software") -> tuple[uuid.UUID, uuid.UUID]:
    org = uuid.uuid4()
    cid = uuid.uuid4()
    with get_sessionmaker()() as db:
        db.add(Organization(id=org, name="Camp test", slug=f"camp-{org.hex[:10]}", is_active=True))
        db.flush()
        db.add(Campaign(id=cid, organization_id=org, name="Demo week", strategy_id=strategy, status=status,
                        purpose="To invite them to a demo of our CRM", audience="Real estate agencies with sales teams"))
        db.commit()
    return org, cid


def _drop(org: uuid.UUID) -> None:
    with get_sessionmaker()() as db:
        db.execute(delete(Organization).where(Organization.id == org))
        db.commit()


@pytest.mark.parametrize("status", ["draft", "paused", "completed"])
def test_only_an_active_campaign_can_be_called(phones: Install, status: str) -> None:  # noqa: F811
    org, cid = _campaign(status)
    try:
        r = phones().dial(campaign_id=str(cid))
        assert r.status_code == 403 and f"The campaign is {status}" in r.text
    finally:
        _drop(org)


def test_a_campaign_call_carries_its_purpose_audience_and_strategy(phones: Install) -> None:  # noqa: F811
    org, cid = _campaign("active")
    try:
        p = phones()
        call_id, _ = p.answered(campaign_id=str(cid))
        call = p.get(call_id)
        assert call["campaign_id"] == str(cid) and call["purpose"] == "To invite them to a demo of our CRM"
        context = p.service._context(p.service.calls[uuid.UUID(call_id)])
        assert "Reason for the call: To invite them to a demo of our CRM" in context
        assert "customers like: Real estate agencies with sales teams" in context
        assert "Campaign sales strategy: software" in context
        assert campaigns.for_call(None, cid)["strategy_id"] == "software"
    finally:
        _drop(org)


def test_the_do_not_call_list_still_wins_over_a_campaign(phones: Install) -> None:  # noqa: F811
    org, cid = _campaign("active")
    with get_sessionmaker()() as db:
        db.add(DoNotCall(phone_number=NUMBER, source="api", reason="test"))
        db.commit()
    try:
        r = phones().dial(campaign_id=str(cid))
        assert r.status_code == 403 and "do-not-call" in r.text
    finally:
        with get_sessionmaker()() as db:
            db.execute(delete(DoNotCall).where(DoNotCall.phone_number == NUMBER))
            db.commit()
        _drop(org)


def test_the_campaigns_strategy_decides_how_john_sells(shop: Any) -> None:  # noqa: F811
    import asyncio

    sales = shop.client.app.state.ai.conversations.sales
    p = asyncio.run(sales.plan("Hello there, who is this?", [], [], focus="- Campaign sales strategy: property"))
    assert p.meta["strategy"] == "property" and "property viewing" in p.guidance


from tests.test_sales_api import shop  # noqa: E402,F401


def test_a_call_cannot_use_another_organizations_campaign(office: Office) -> None:  # noqa: F811
    org, cid = _campaign("active")
    try:
        with pytest.raises(campaigns.CampaignNotFoundError):
            campaigns.for_call(office.org, cid)  # what the Call Workspace checks before dialling
        assert campaigns.for_call(org, cid)["status"] == "active"
    finally:
        _drop(org)
