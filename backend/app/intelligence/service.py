"""Storage for product intelligence. Database work runs in a thread, never while the model writes."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from sqlalchemy import func, or_, select

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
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


class ProspectNotFoundError(NotFoundError):
    code = "prospect_not_found"


class DuplicateProspectError(ConflictError):
    code = "duplicate_prospect"


_SUFFIX = re.compile(r"\b(?:pvt|private|ltd|limited|llc|inc|co|company|corp|corporation|plc|smc)\b")


def company_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _SUFFIX.sub("", name.lower()))


def domain_of(url: str | None) -> str:
    from urllib.parse import urlparse

    host = urlparse(url or "").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _duplicate(db: Any, report_id: uuid.UUID, name: str, website: str | None) -> Prospect | None:
    key, domain = company_key(name), domain_of(website)
    for p in db.scalars(select(Prospect).where(Prospect.report_id == report_id)).all():
        if (key and company_key(p.company_name) == key) or (domain and domain_of(p.website) == domain):
            return p
    return None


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


def add_prospect(user: User, report_id: uuid.UUID, body: ProspectCreate, settings: Settings, source: str = "manual") -> dict[str, Any]:
    with get_sessionmaker()() as db:
        r = _report(db, user.organization_id, report_id)
        if (same := _duplicate(db, r.id, body.company_name, body.website)) is not None:
            raise DuplicateProspectError(f'"{same.company_name}" is already in this report.')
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
        p = Prospect(report_id=r.id, **body.model_dump(exclude={"evidence"}), evidence=evidence, score=total, breakdown=breakdown,
                     do_not_call=blocked, source=source)
        db.add(p)
        db.commit()
        db.refresh(p)
        return _prospect_dict(p)


async def discover(user: User, report_id: uuid.UUID, city: str, industry: str, settings: Settings) -> dict[str, Any]:
    """Companies from OpenStreetMap, scored and saved as NOT CONTACTED; duplicates are skipped."""
    from app.intelligence import discovery
    from app.intelligence.schemas import Evidence

    def country() -> str:
        with get_sessionmaker()() as db:
            return _report(db, user.organization_id, report_id).country

    found = await discovery.discover(city, await asyncio.to_thread(country), industry)
    added: list[dict[str, Any]] = []
    skipped = 0
    for f in found:
        body = ProspectCreate(
            company_name=f.company_name, industry=f.industry, country=f.country, city=f.city, website=f.website,
            evidence=[Evidence(finding=f"Listed on OpenStreetMap as {f.tag} in {f.city}", source_url=f.source_url, observed_on=None)],
            contact_channel="business_phone" if f.phone and len(re.sub(r"\D", "", f.phone)) >= 6 else None,
            contact_value=f.phone if f.phone and len(re.sub(r"\D", "", f.phone)) >= 6 else None,
            contact_source_url=f.source_url if f.phone and len(re.sub(r"\D", "", f.phone)) >= 6 else None,
        )
        try:
            added.append(await asyncio.to_thread(add_prospect, user, report_id, body, settings, "openstreetmap"))
        except DuplicateProspectError:
            skipped += 1
    return {"found": len(found), "added": len(added), "skipped_duplicates": skipped, "source": "OpenStreetMap (ODbL)", "prospects": added}


async def verify(user: User, report_id: uuid.UUID, prospect_id: uuid.UUID) -> dict[str, Any]:
    from app.intelligence.discovery import verify_website

    def load() -> str | None:
        with get_sessionmaker()() as db:
            _report(db, user.organization_id, report_id)
            p = db.scalar(select(Prospect).where(Prospect.id == prospect_id, Prospect.report_id == report_id))
            if p is None:
                raise ProspectNotFoundError("Prospect not found.")
            return p.website

    website = await asyncio.to_thread(load)
    result = await verify_website(website) if website else {"reachable": False, "error": "No website given"}

    def save() -> dict[str, Any]:
        with get_sessionmaker()() as db:
            p = db.get(Prospect, prospect_id)
            assert p is not None
            p.verification = result
            db.commit()
            db.refresh(p)
            return _prospect_dict(p)

    return await asyncio.to_thread(save)


async def suggest(user: User, query: str, product_id: uuid.UUID | None) -> dict[str, Any]:
    """Lead Finder for any product: "Laptop", "CRM software", a product in the catalogue."""
    from app.intelligence.discovery import supported_industries, tags_for
    from app.sales.strategies import Strategies

    category, name = query.strip()[:100] or None, None
    if product_id is not None:
        def load() -> tuple[str | None, str]:
            with get_sessionmaker()() as db:
                p = db.get(Product, product_id)
                if p is None or (p.organization_id not in (None, user.organization_id)):
                    raise ReportNotFoundError("Product not found.")
                return p.category, p.name
        category, name = await asyncio.to_thread(load)
    strategy = Strategies().for_product(category, name)
    known = set(supported_industries())
    industries = [i for i in strategy.buyers if i in known and tags_for(i)]
    return {
        "query": query or name or "", "strategy": strategy.id, "strategy_name": strategy.name, "industries": industries,
        "note": "Businesses that may buy this; private people are never searched. Each result must still be checked by a person.",
    }
