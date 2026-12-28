"""Campaigns: kept in the organization, never call anyone themselves."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, NotFoundError
from app.database.session import get_sessionmaker
from app.models import Call, Campaign, CampaignLead, DoNotCall, Lead, LeadStatus, Product, User
from app.sales.playbook import load_playbook
from app.sales.strategies import Strategies, Strategy


class CampaignNotFoundError(NotFoundError):
    code = "campaign_not_found"


class ValidationAppError(AppError):
    status_code = 422
    code = "invalid_campaign"


def strategies() -> Strategies:
    try:
        return Strategies(load_playbook(get_settings().sales_playbook_file).strategies)
    except ValueError:
        return Strategies()


def _strategy_dict(s: Strategy) -> dict[str, Any]:
    return {"id": s.id, "name": s.name, "learn": s.learn, "pitch": s.pitch, "objections": s.objections,
            "visit": s.visit, "team": s.team, "buyers": s.buyers}


def all_strategies() -> list[dict[str, Any]]:
    st = strategies()
    return [_strategy_dict(s) for s in [*st.items, st.general]]


def resolve(c: Campaign, category: str | None) -> tuple[Strategy, bool]:
    st = strategies()
    if c.strategy_id and (chosen := st.by_id(c.strategy_id)):
        return chosen, False
    return st.for_product(category, c.product_name), True


def _visible_leads(org: uuid.UUID) -> Any:
    return or_(Lead.organization_id == org, Lead.organization_id.is_(None))


def _campaign(db: Session, user: User, campaign_id: uuid.UUID) -> Campaign:
    c = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.organization_id == user.organization_id))
    if c is None:
        raise CampaignNotFoundError("Campaign not found.")
    return c


def _product(db: Session, user: User, product_id: uuid.UUID | None) -> Product | None:
    if product_id is None:
        return None
    p = db.scalar(select(Product).where(Product.id == product_id,
                                        or_(Product.organization_id.is_(None), Product.organization_id == user.organization_id)))
    if p is None:
        raise ValidationAppError("That product does not exist.")
    return p


def _check_strategy(strategy_id: str | None) -> str | None:
    if strategy_id and strategies().by_id(strategy_id) is None:
        raise ValidationAppError(f'There is no sales strategy "{strategy_id}".')
    return strategy_id or None


def _blocked(db: Session, phones: list[str]) -> set[str]:
    if not phones:
        return set()
    return set(db.scalars(select(DoNotCall.phone_number).where(DoNotCall.phone_number.in_(phones))).all())


def _summary(db: Session, c: Campaign, lead_rows: list[tuple[Lead, Any]] | None = None) -> dict[str, Any]:
    category = db.scalar(select(Product.category).where(Product.id == c.product_id)) if c.product_id else None
    strategy, auto = resolve(c, category)
    if lead_rows is None:
        lead_rows = list(db.execute(
            select(Lead, CampaignLead.added_at).join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(CampaignLead.campaign_id == c.id)
        ).all())
    blocked = _blocked(db, [lead.phone_number for lead, _ in lead_rows if lead.phone_number])
    callable_ = sum(1 for lead, _ in lead_rows
                    if lead.phone_number and lead.phone_number not in blocked and lead.status is not LeadStatus.DO_NOT_CONTACT)
    calls = db.scalar(select(func.count()).select_from(Call).where(Call.campaign_id == c.id)) or 0
    return {
        "id": c.id, "name": c.name, "product_id": c.product_id, "product_name": c.product_name,
        "strategy": _strategy_dict(strategy), "strategy_auto": auto, "audience": c.audience, "purpose": c.purpose,
        "status": c.status, "leads": len(lead_rows), "callable": callable_, "calls": calls,
        "created_at": c.created_at, "updated_at": c.updated_at,
    }


def list_campaigns(user: User) -> list[dict[str, Any]]:
    with get_sessionmaker()() as db:
        rows = db.scalars(select(Campaign).where(Campaign.organization_id == user.organization_id)
                          .order_by(Campaign.created_at.desc())).all()
        return [_summary(db, c) for c in rows]


def read(user: User, campaign_id: uuid.UUID) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        c = _campaign(db, user, campaign_id)
        rows = list(db.execute(
            select(Lead, CampaignLead.added_at).join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(CampaignLead.campaign_id == c.id).order_by(Lead.score.desc(), CampaignLead.added_at)
        ).all())
        blocked = _blocked(db, [lead.phone_number for lead, _ in rows if lead.phone_number])
        last: dict[uuid.UUID, Call] = {}
        if rows:
            for call in db.scalars(select(Call).where(Call.lead_id.in_([lead.id for lead, _ in rows]))
                                   .order_by(Call.started_at)).all():
                last[call.lead_id] = call  # type: ignore[index]
        out = _summary(db, c, rows)
        out["lead_list"] = [{
            "id": lead.id, "name": lead.name, "phone_number": lead.phone_number, "status": lead.status.value,
            "score": lead.score,
            "do_not_call": bool(lead.phone_number in blocked or lead.status is LeadStatus.DO_NOT_CONTACT),
            "last_call_status": last[lead.id].status.value if lead.id in last else None,
            "last_call_at": last[lead.id].started_at if lead.id in last else None,
            "added_at": added,
        } for lead, added in rows]
        return out


def create(user: User, body: dict[str, Any]) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        product = _product(db, user, body.get("product_id"))
        c = Campaign(
            organization_id=user.organization_id, name=body["name"], product_id=product.id if product else None,
            product_name=product.name if product else None, strategy_id=_check_strategy(body.get("strategy_id")),
            audience=(body.get("audience") or "").strip() or None,
            purpose=(body.get("purpose") or "").strip() or (f"To tell them about the {product.name}" if product else None),
            status=body.get("status") or "draft", created_by=user.id,
        )
        db.add(c)
        db.commit()
        db.refresh(c)
        return _summary(db, c)


def update(user: User, campaign_id: uuid.UUID, changes: dict[str, Any]) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        c = _campaign(db, user, campaign_id)
        if "product_id" in changes:
            product = _product(db, user, changes["product_id"])
            c.product_id, c.product_name = (product.id, product.name) if product else (None, None)
        if "strategy_id" in changes:
            c.strategy_id = _check_strategy(changes["strategy_id"])
        for key in ("name", "status"):
            if changes.get(key) is not None:
                setattr(c, key, changes[key])
        for key in ("audience", "purpose"):
            if key in changes:
                setattr(c, key, (changes[key] or "").strip() or None)
        db.commit()
        db.refresh(c)
        return _summary(db, c)


def remove(user: User, campaign_id: uuid.UUID) -> None:
    """Deletes the campaign only: its leads, customers and calls stay."""
    with get_sessionmaker()() as db:
        db.delete(_campaign(db, user, campaign_id))
        db.commit()


def add_leads(user: User, campaign_id: uuid.UUID, lead_ids: list[uuid.UUID]) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        c = _campaign(db, user, campaign_id)
        found = set(db.scalars(select(Lead.id).where(Lead.id.in_(lead_ids), _visible_leads(user.organization_id))).all())
        if missing := [str(i) for i in lead_ids if i not in found]:
            raise ValidationAppError(f"Unknown leads: {', '.join(missing[:5])}")
        have = set(db.scalars(select(CampaignLead.lead_id).where(CampaignLead.campaign_id == c.id)).all())
        for lead_id in dict.fromkeys(lead_ids):
            if lead_id not in have:
                db.add(CampaignLead(campaign_id=c.id, lead_id=lead_id))
        db.commit()
    return read(user, campaign_id)


def remove_lead(user: User, campaign_id: uuid.UUID, lead_id: uuid.UUID) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        c = _campaign(db, user, campaign_id)
        db.execute(delete(CampaignLead).where(and_(CampaignLead.campaign_id == c.id, CampaignLead.lead_id == lead_id)))
        db.commit()
    return read(user, campaign_id)


def for_call(organization_id: uuid.UUID | None, campaign_id: uuid.UUID) -> dict[str, Any]:
    """What an outbound call needs from its campaign. Only active campaigns may call."""
    with get_sessionmaker()() as db:
        q = select(Campaign).where(Campaign.id == campaign_id)
        if organization_id is not None:
            q = q.where(Campaign.organization_id == organization_id)
        c = db.scalar(q)
        if c is None:
            raise CampaignNotFoundError("Campaign not found.")
        category = db.scalar(select(Product.category).where(Product.id == c.product_id)) if c.product_id else None
        strategy, _ = resolve(c, category)
        return {"status": c.status, "purpose": c.purpose, "audience": c.audience, "strategy_id": strategy.id,
                "product_name": c.product_name, "name": c.name}


def status_counts(user: User) -> dict[str, int]:
    with get_sessionmaker()() as db:
        return dict(Counter(db.scalars(select(Campaign.status).where(Campaign.organization_id == user.organization_id)).all()))
