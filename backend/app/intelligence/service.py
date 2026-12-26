"""Storage for product intelligence. Database work runs in a thread, never while the model writes."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from sqlalchemy import func, or_, select

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.database.session import get_sessionmaker
from app.ai.services.llm_service import LLMService
from app.intelligence.analysis import ProductFacts
from app.intelligence.profile import SECTIONS, build_profile
from app.intelligence.report import BASIS
from app.intelligence.schemas import MarketInfo, ProductOverview, ProspectCreate, ReportCreate
from app.intelligence.scoring import CRITERIA, Candidate, grade, product_terms, score
from app.intelligence.strategy import build_strategy
from app.models import DoNotCall, Product, ProductResearchReport, Prospect, User


class ProductNotFoundError(NotFoundError):
    code = "product_not_found"


class ReportNotFoundError(NotFoundError):
    code = "report_not_found"


def _visible(org: uuid.UUID) -> Any:
    return or_(Product.organization_id.is_(None), Product.organization_id == org)


def _product(db: Any, org: uuid.UUID, product_id: uuid.UUID) -> Product:
    product = db.scalar(select(Product).where(Product.id == product_id, _visible(org)))
    if product is None:
        raise ProductNotFoundError("Product not found.")
    return product


def products(user: User) -> list[ProductOverview]:
    with get_sessionmaker()() as db:
        counts = dict(db.execute(
            select(ProductResearchReport.product_id, func.count())
            .where(ProductResearchReport.organization_id == user.organization_id)
            .group_by(ProductResearchReport.product_id)
        ).all())
        rows = db.scalars(select(Product).where(_visible(user.organization_id), Product.is_active.is_(True)).order_by(Product.name)).all()
        out = []
        for p in rows:
            facts = ProductFacts.of(p)
            out.append(ProductOverview(
                id=p.id, name=p.name, category=p.category, completeness=facts.completeness,
                missing=facts.summary()["missing"], market=MarketInfo.model_validate(p.market or {}),
                reports=counts.get(p.id, 0),
            ))
        return out


def save_market(user: User, product_id: uuid.UUID, market: MarketInfo) -> ProductOverview:
    with get_sessionmaker()() as db:
        product = _product(db, user.organization_id, product_id)
        product.market = market.model_dump(mode="json")
        db.commit()
    return next(p for p in products(user) if p.id == product_id)


def _facts(user: User, product_id: uuid.UUID) -> ProductFacts:
    with get_sessionmaker()() as db:
        return ProductFacts.of(_product(db, user.organization_id, product_id))


async def create_report(user: User, body: ReportCreate, llm: LLMService | None) -> uuid.UUID:
    facts = await asyncio.to_thread(_facts, user, body.product_id)
    industries = list(dict.fromkeys(body.industries))
    profile = await build_profile(facts, body.country, industries, llm if body.use_ai else None)
    if not body.use_ai:
        profile.warnings[0] = "Generated with built-in rules (AI switched off for this report): check every suggestion."
    sections = profile.sections
    content = {
        "product": facts.summary(),
        "profile": sections,
        "fit_summary": profile.fit_summary,
        "strategy": build_strategy(profile, body.country),
        "scoring_criteria": CRITERIA,
        "terms": product_terms(sections, " ".join([facts.description or "", *facts.features])),
        "legend": BASIS,
        "unverified_findings": sum(1 for k in SECTIONS for i in sections[k] if i["basis"].endswith("assumption")),
    }
    warnings = list(profile.warnings)
    if facts.missing():
        warnings.append("Missing product information: " + ", ".join(m.replace("_", " ") for m in facts.missing()) + ". Add it for a better profile.")

    def save() -> uuid.UUID:
        with get_sessionmaker()() as db:
            report = ProductResearchReport(
                organization_id=user.organization_id, product_id=body.product_id, created_by=user.id,
                country=body.country, industries=industries, generator=profile.generator, model=profile.model,
                content=content, warnings=warnings,
            )
            db.add(report)
            db.commit()
            return report.id

    return await asyncio.to_thread(save)


def _report(db: Any, org: uuid.UUID, report_id: uuid.UUID) -> ProductResearchReport:
    report = db.scalar(select(ProductResearchReport).where(ProductResearchReport.id == report_id, ProductResearchReport.organization_id == org))
    if report is None:
        raise ReportNotFoundError("Report not found.")
    return report


def _prospect_dict(p: Prospect) -> dict[str, Any]:
    from app.intelligence.schemas import ProspectRead

    return ProspectRead.model_validate(p).model_dump(mode="json") | {"grade": grade(p.score)}


def read_report(user: User, report_id: uuid.UUID) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        r = _report(db, user.organization_id, report_id)
        name = db.scalar(select(Product.name).where(Product.id == r.product_id)) or "Unknown product"
        prospects = db.scalars(select(Prospect).where(Prospect.report_id == r.id).order_by(Prospect.score.desc(), Prospect.created_at)).all()
        return {
            "id": str(r.id), "product_id": str(r.product_id), "product_name": name, "country": r.country,
            "industries": r.industries, "generator": r.generator, "model": r.model, "content": r.content,
            "warnings": r.warnings, "created_at": r.created_at.isoformat(), "prospects": [_prospect_dict(p) for p in prospects],
        }


def list_reports(user: User, product_id: uuid.UUID | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    with get_sessionmaker()() as db:
        where = [ProductResearchReport.organization_id == user.organization_id]
        if product_id:
            where.append(ProductResearchReport.product_id == product_id)
        total = db.scalar(select(func.count()).select_from(ProductResearchReport).where(*where)) or 0
        count = select(func.count()).where(Prospect.report_id == ProductResearchReport.id).scalar_subquery()
        rows = db.execute(
            select(ProductResearchReport, Product.name, count).join(Product, Product.id == ProductResearchReport.product_id)
            .where(*where).order_by(ProductResearchReport.created_at.desc()).limit(limit).offset(offset)
        ).all()
        items = [{
            "id": r.id, "product_id": r.product_id, "product_name": name, "country": r.country, "industries": r.industries,
            "generator": r.generator, "model": r.model, "warnings": r.warnings, "prospects": n, "created_at": r.created_at,
        } for r, name, n in rows]
        return items, total


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def add_prospect(user: User, report_id: uuid.UUID, body: ProspectCreate, settings: Settings) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        r = _report(db, user.organization_id, report_id)
        evidence = [e.model_dump(mode="json") for e in body.evidence]
        candidate = Candidate(**(body.model_dump(exclude={"evidence"}) | {"evidence": evidence}))
        total, breakdown = score(candidate, {"profile": r.content["profile"], "terms": r.content.get("terms"), "country": r.country})
        blocked = False
        if body.contact_channel == "business_phone" and body.contact_value:
            from app.telephony.numbers import normalize

            wanted = {normalize(body.contact_value, settings), body.contact_value.strip()}
            digits = _digits(body.contact_value)
            blocked = bool(db.scalar(select(DoNotCall.id).where(DoNotCall.phone_number.in_(wanted)).limit(1))) or any(
                _digits(n).endswith(digits[-9:]) for n in db.scalars(select(DoNotCall.phone_number)).all() if len(digits) >= 9
            )
        p = Prospect(report_id=r.id, **body.model_dump(exclude={"evidence"}), evidence=evidence, score=total, breakdown=breakdown, do_not_call=blocked)
        db.add(p)
        db.commit()
        db.refresh(p)
        return _prospect_dict(p)
