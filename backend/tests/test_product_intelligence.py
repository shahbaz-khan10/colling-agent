"""Phase 7 task 01: product intelligence, the ideal customer profile, research strategy,
customer fit scoring and the report. The model is scripted; storage tests need PostgreSQL."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.ai.services.llm_service import LLMService
from app.auth.deps import current_user
from app.core.config import get_settings
from app.database.session import get_sessionmaker
from app.intelligence.analysis import ProductFacts
from app.intelligence.profile import build_profile, unsupported
from app.intelligence.report import markdown
from app.intelligence.scoring import Candidate, grade, score
from app.intelligence.strategy import build_strategy
from app.main import app
from app.models import DoNotCall, Organization, Product, ProductResearchReport, User
from tests.fakes import FAKE_MODEL, FakeProvider

API = "/api/v1/intelligence"

CALLING_AGENT = dict(
    name="Test AI Calling Agent", category="Software",
    description="An AI agent that calls leads, answers questions about products and books appointments.",
    features=["Calls new leads within a minute", "Answers product questions", "Books test drives and viewings"],
    price=Decimal("49900"), currency="PKR",
    market={"target_market": ["Car dealerships"], "problems_solved": ["Leads wait too long for a call"],
            "competitors": ["Human call centre"], "unique_benefits": ["Answers in Urdu and English"]},
)
BARE = dict(name="Test Mystery Box", category=None, description=None, features=[], price=None, currency=None, market={})


def facts(**over: Any) -> ProductFacts:
    base = dict(CALLING_AGENT) | over
    return ProductFacts(id=str(uuid.uuid4()), name=base["name"], category=base["category"], description=base["description"],
                        features=base["features"], specifications=[], price=base["price"], currency=base["currency"],
                        offers=[], limitations=[], market=base["market"])


def llm(*replies: dict[str, Any] | str) -> tuple[LLMService, FakeProvider]:
    provider = FakeProvider([r if isinstance(r, str) else json.dumps(r) for r in replies])
    return LLMService(provider, get_settings().model_copy(update={"ollama_model": FAKE_MODEL})), provider


def answer(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "industries": [{"value": "Real estate agencies", "reason": "They get many enquiries that need a quick call"}],
        "company_types": [{"value": "Multi-branch car dealers", "reason": "Many leads across branches"}],
        "company_sizes": [{"value": "11-50", "reason": "Has a small sales team"}, {"value": "huge", "reason": "invalid"}],
        "locations": [{"value": "Lahore", "reason": "Large business city"}],
        "departments": [{"value": "Sales", "reason": "Owns lead follow-up"}],
        "decision_makers": [{"value": "Head of sales", "reason": "Decides on sales tools"}],
        "customer_problems": [{"value": "Slow follow-up of web leads", "reason": "Leads go cold"}],
        "benefits": [{"value": "Every lead gets an answer", "reason": "It calls new leads within a minute"}],
        "competitors": [{"value": "Manual calling by staff", "reason": "What most use today"}],
        "fit_summary": "Dealers with many leads fit because the agent calls them at once.",
        "keywords": ["car dealership", "real estate agency"],
    }
    return base | over


pytestmark_any = pytest.mark.anyio


# --- 1. single product, 5. missing information, 6. unsupported assumptions -------------------


@pytest.mark.anyio
async def test_single_product_profile_keeps_seller_facts_first_and_labels_ai_as_unverified() -> None:
    service, provider = llm(answer())
    profile = await build_profile(facts(), "Pakistan", [], service)
    ind = profile.sections["industries"]
    assert ind[0] == {"value": "Car dealerships", "reason": "The seller's own target market", "basis": "seller"}
    assert {"value": "Real estate agencies", "basis": "ai_assumption"}.items() <= ind[1].items()
    assert profile.sections["locations"][0]["value"] == "Pakistan" and profile.sections["locations"][0]["basis"] == "seller"
    assert [s["value"] for s in profile.sections["company_sizes"]] == ["11-50"]  # "huge" is not a size
    assert profile.generator == "ai" and profile.model == FAKE_MODEL
    sent = provider.requests[0][1].content
    assert "Target country: Pakistan" in sent and "Car dealerships" in sent


@pytest.mark.anyio
async def test_ai_contact_details_links_and_invented_figures_are_removed() -> None:
    service, _ = llm(answer(industries=[
        {"value": "Banks", "reason": "Call sales@bank.pk to buy"},
        {"value": "Hospitals", "reason": "See www.hospitals.com"},
        {"value": "Telecoms", "reason": "73% of telecoms miss leads"},
        {"value": "Schools", "reason": "They answer parents' calls"},
    ]))
    profile = await build_profile(facts(), "Pakistan", [], service)
    values = [i["value"] for i in profile.sections["industries"]]
    assert "Schools" in values and not {"Banks", "Hospitals", "Telecoms"} & set(values)
    assert any("3 AI suggestion(s) were removed" in w for w in profile.warnings)


def test_unsupported_keeps_figures_that_the_catalogue_has() -> None:
    known = facts().text()
    assert unsupported("Costs 49900 PKR", known) is None
    assert unsupported("Saves 40 hours a week", known) == "a figure the catalogue does not contain"
    assert unsupported("Call +92 300 1234567", known) == "contact details"


@pytest.mark.anyio
async def test_missing_product_information_is_reported_and_the_model_is_not_asked_to_guess() -> None:
    service, provider = llm(answer())
    bare = facts(**BARE)
    assert bare.missing() == ["description", "features", "price", "target_market", "problems_solved", "competitors", "unique_benefits"]
    assert bare.completeness == 0 and not bare.enough_for_ai
    profile = await build_profile(bare, "Pakistan", [], service)
    assert provider.requests == []
    assert profile.generator == "rules"
    assert "no description or features" in profile.warnings[0]
    assert any("No built-in rule matches" in w for w in profile.warnings)


@pytest.mark.anyio
async def test_an_unusable_model_answer_falls_back_to_labelled_rules() -> None:
    service, _ = llm("this is not json")
    profile = await build_profile(facts(), "Pakistan", [], service)
    assert profile.generator == "rules" and "did not answer usably" in profile.warnings[0]
    rule_items = [i for i in profile.sections["industries"] if i["basis"] == "rule_assumption"]
    assert rule_items and all("not research" in i["reason"] for i in rule_items)


# --- 3. industries, 4. countries ------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(("country", "industries", "registry"), [
    ("Pakistan", ["Real estate agencies"], "SECP"),
    ("United Kingdom", ["Insurance", "Car dealerships"], "Companies House"),
    ("Kenya", [], "official company registry of Kenya"),
])
async def test_countries_and_focus_industries_shape_profile_and_strategy(country: str, industries: list[str], registry: str) -> None:
    service, provider = llm(answer())
    profile = await build_profile(facts(), country, industries, service)
    chosen = [i["value"] for i in profile.sections["industries"] if i["reason"].startswith("Chosen by you")]
    assert chosen == industries
    assert f"Focus industries: {', '.join(industries) or 'none given'}" in provider.requests[0][1].content
    strategy = build_strategy(profile, country)
    assert any(registry in s["name"] for s in strategy["sources"])
    assert all(country in x or "Lahore" in x for x in strategy["example_searches"])
    assert any("Do Not Call" in c for c in strategy["compliance"])
    assert any("Private persons" in n for n in strategy["never_collect"])


# --- 7. customer fit scoring ----------------------------------------------------------------


def _report() -> dict[str, Any]:
    return {
        "country": "Pakistan",
        "terms": ["lead", "follow-up", "call", "appointment"],
        "profile": {"industries": [{"value": "Car dealerships"}, {"value": "Real estate agencies"}],
                    "company_sizes": [{"value": "11-50"}, {"value": "51-200"}]},
    }


def test_a_well_evidenced_company_scores_high_with_a_reason_per_factor() -> None:
    recent = (date.today() - timedelta(days=30)).isoformat()
    c = Candidate(
        company_name="Example Motors", industry="Car dealerships", country="Pakistan", company_size="51-200",
        website="https://examplemotors.pk", description="Dealer that gets many web leads and books appointment visits",
        evidence=[
            {"finding": "Job advert for a call centre agent to follow up leads", "source_url": "https://examplemotors.pk/careers", "observed_on": recent},
            {"finding": "Opened a second branch", "source_url": "https://news.example/branch", "observed_on": recent},
            {"finding": "Reviews say nobody called back", "source_url": "https://reviews.example/em", "observed_on": recent},
        ],
        contact_channel="business_phone", contact_value="+92 42 111 000 000", contact_source_url="https://examplemotors.pk/contact",
    )
    total, b = score(c, _report())
    assert total == 100 and grade(total) == "strong fit"
    assert set(b) == {"industry_relevance", "product_suitability", "evidence_of_need", "company_size_and_location", "business_activity", "contact_reliability"}
    assert all(f["reason"] for f in b.values())


def test_unsourced_evidence_and_guesses_earn_nothing() -> None:
    c = Candidate(company_name="Unknown Co", evidence=[{"finding": "I think they need it", "source_url": None}],
                  contact_channel="business_email", contact_value="info@unknown.example")
    total, b = score(c, _report())
    assert b["evidence_of_need"]["points"] == 0 and "unverified" in b["evidence_of_need"]["reason"]
    assert b["contact_reliability"]["points"] == 2
    assert total <= 10 and grade(total) == "weak fit"


def test_wrong_country_size_and_old_evidence_lower_the_score() -> None:
    old = (date.today() - timedelta(days=800)).isoformat()
    c = Candidate(company_name="Far Away Realty", industry="Estate management", country="Canada", company_size="1000+",
                  evidence=[{"finding": "Lead follow-up project", "source_url": "https://far.example/a", "observed_on": old}])
    _, b = score(c, _report())
    assert b["industry_relevance"]["points"] == 15  # close to "Real estate agencies"
    assert b["company_size_and_location"]["points"] == 0
    assert b["business_activity"]["points"] == 4


# --- 8. report generation (no database) ------------------------------------------------------


def test_markdown_report_has_every_section_and_labels() -> None:
    f = facts()
    content = {
        "product": f.summary(),
        "profile": {"industries": [{"value": "Car dealerships", "reason": "Seller", "basis": "seller"},
                                   {"value": "Banks", "reason": "AI", "basis": "ai_assumption"}]},
        "fit_summary": None,
        "strategy": build_strategy(SimpleNamespace(sections={k: [] for k in ("industries", "locations", "customer_problems", "departments")} | {"industries": [{"value": "Car dealerships"}]}, keywords=["dealer"]), "Pakistan"),  # type: ignore[arg-type]
        "scoring_criteria": [{"factor": "industry_relevance", "max": 25, "how": "x"}],
    }
    md = markdown({"content": content, "country": "Pakistan", "generator": "ai", "model": "m", "created_at": "now", "warnings": ["w1"], "prospects": []})
    for heading in ("## Product summary", "## Ideal customer profile", "### Target industries", "### Target locations",
                    "### Search keywords", "### Customer problems", "### Product benefits", "## Research strategy", "## Scoring criteria", "## Warnings"):
        assert heading in md
    assert "AI suggestion, unverified" in md and "given by the seller" in md and "Nobody has been contacted" in md


# --- API with PostgreSQL: 2. multiple products, storage, export, prospects ---------------------


@pytest.fixture
def office() -> Iterator[SimpleNamespace]:
    tag = uuid.uuid4().hex[:8]
    with get_sessionmaker()() as db:
        org = Organization(name=f"Intel test {tag}", slug=f"intel-{tag}")
        db.add(org)
        db.flush()
        user = User(organization_id=org.id, email=f"intel-{tag}@example.com", full_name="Tester")
        agent = Product(**(CALLING_AGENT | {"name": f"Intel {tag} Calling Agent"}), name_key=f"intel {tag} calling agent", organization_id=org.id)
        car = Product(name=f"Intel {tag} Hatchback", name_key=f"intel {tag} hatchback", category="Cars", organization_id=org.id,
                      description="A small hatchback car for city driving.", features=["Low fuel use"], price=Decimal("3890000"), currency="PKR")
        bare = Product(**(BARE | {"name": f"Intel {tag} Box"}), name_key=f"intel {tag} box", organization_id=org.id)
        db.add_all([user, agent, car, bare])
        db.commit()
        ids = SimpleNamespace(org=org.id, user=user.id, agent=agent.id, car=car.id, bare=bare.id)
    with get_sessionmaker()() as db:
        signed_in = db.get(User, ids.user)
        db.expunge(signed_in)
    app.dependency_overrides[current_user] = lambda: signed_in
    saved = getattr(app.state, "ai", None)
    try:
        with TestClient(app) as client:
            service, provider = llm(answer())
            app.state.ai = SimpleNamespace(llm=service)
            yield SimpleNamespace(client=client, provider=provider, **vars(ids))
    finally:
        app.state.ai = saved
        app.dependency_overrides.pop(current_user, None)
        with get_sessionmaker()() as db:  # only what this test made
            db.execute(delete(DoNotCall).where(DoNotCall.reason == f"intel test {ids.org}"))
            db.execute(delete(Product).where(Product.organization_id == ids.org))
            db.execute(delete(Organization).where(Organization.id == ids.org))
            db.commit()


pytest_db = pytest.mark.db


@pytest_db
def test_products_overview_shows_completeness_and_market_can_be_saved(office: SimpleNamespace) -> None:
    c = office.client
    rows = {r["name"].split()[-1]: r for r in c.get(f"{API}/products").json() if r["id"] in {str(office.agent), str(office.car), str(office.bare)}}
    assert rows["Box"]["completeness"] == 0 and rows["Agent"]["completeness"] == 100
    r = c.put(f"{API}/products/{office.car}/market", json={"target_market": ["Ride-hailing drivers"], "packages": [{"name": "Basic", "price": "38.9 lakh"}]})
    assert r.status_code == 200 and r.json()["market"]["target_market"] == ["Ride-hailing drivers"]
    assert c.put(f"{API}/products/{uuid.uuid4()}/market", json={}).status_code == 404


@pytest_db
def test_report_is_generated_stored_listed_and_exported(office: SimpleNamespace) -> None:
    c = office.client
    r = c.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan", "industries": ["Real estate agencies"]})
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["generator"] == "ai" and rep["country"] == "Pakistan" and rep["industries"] == ["Real estate agencies"]
    assert rep["content"]["product"]["price"] == "49,900.00 PKR"
    assert rep["content"]["unverified_findings"] > 0
    assert c.get(f"{API}/reports", params={"product_id": str(office.agent)}).json()["total"] == 1
    md = c.get(f"{API}/reports/{rep['id']}/export")
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"] and "# Customer targeting report" in md.text
    js = c.get(f"{API}/reports/{rep['id']}/export", params={"format": "json"}).json()
    assert js["id"] == rep["id"]


@pytest_db
def test_multiple_products_are_analysed_one_by_one(office: SimpleNamespace) -> None:
    r = office.client.post(f"{API}/reports/batch", json={"product_ids": [str(office.agent), str(office.car), str(office.bare)], "country": "United Kingdom"})
    assert r.status_code == 201, r.text
    gens = {x["product_id"]: x["generator"] for x in r.json()}
    assert gens[str(office.agent)] == "ai" and gens[str(office.car)] == "ai" and gens[str(office.bare)] == "rules"
    assert len(office.provider.requests) == 2  # the bare product was never sent to the model
    bare = next(x for x in r.json() if x["product_id"] == str(office.bare))
    assert any("Missing product information" in w for w in bare["warnings"])


@pytest_db
def test_rules_only_report_when_ai_is_switched_off(office: SimpleNamespace) -> None:
    r = office.client.post(f"{API}/reports", json={"product_id": str(office.car), "country": "Pakistan", "use_ai": False}).json()
    assert r["generator"] == "rules" and office.provider.requests == []
    assert "AI switched off" in r["warnings"][0]
    assert any(i["basis"] == "rule_assumption" for i in r["content"]["profile"]["industries"])


@pytest_db
def test_prospects_are_scored_stored_and_checked_against_do_not_call(office: SimpleNamespace) -> None:
    c = office.client
    rep = c.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    with get_sessionmaker()() as db:
        db.add(DoNotCall(phone_number="+924211100099", source="api", reason=f"intel test {office.org}"))
        db.commit()
    body = {
        "company_name": "Example Motors", "industry": "Car dealerships", "country": "Pakistan", "company_size": "11-50",
        "website": "https://examplemotors.pk",
        "evidence": [{"finding": "Hiring staff to call back leads", "source_url": "https://examplemotors.pk/careers", "observed_on": date.today().isoformat()},
                     {"finding": "Someone said they are slow"}],
        "contact_channel": "business_phone", "contact_value": "042 111 000 99", "contact_source_url": "https://examplemotors.pk/contact",
    }
    p = c.post(f"{API}/reports/{rep['id']}/prospects", json=body)
    assert p.status_code == 201, p.text
    p = p.json()
    assert p["breakdown"]["evidence_of_need"]["points"] == 12 and "1 without a source" in p["breakdown"]["evidence_of_need"]["reason"]
    assert p["do_not_call"] is True and p["outreach_status"] == "not_contacted"
    assert p["grade"] in ("strong fit", "possible fit")
    full = c.get(f"{API}/reports/{rep['id']}").json()
    assert full["prospects"][0]["company_name"] == "Example Motors"
    assert "Example Motors" in c.get(f"{API}/reports/{rep['id']}/export").text


@pytest_db
@pytest.mark.parametrize(("change", "message"), [
    ({"contact_channel": "business_email", "contact_value": "ali.khan@gmail.com"}, "personal mailboxes"),
    ({"contact_channel": "business_phone"}, "both the contact channel"),
    ({"evidence": [{"finding": "Something", "source_url": "not a link"}]}, "web link"),
    ({"company_size": "enormous"}, "company_size"),
])
def test_private_or_invalid_prospect_data_is_refused(office: SimpleNamespace, change: dict[str, Any], message: str) -> None:
    rep = office.client.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    r = office.client.post(f"{API}/reports/{rep['id']}/prospects", json={"company_name": "X Ltd"} | change)
    assert r.status_code == 422 and message in r.text


@pytest_db
def test_reports_of_another_organization_are_invisible(office: SimpleNamespace) -> None:
    rep = office.client.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    with get_sessionmaker()() as db:
        other = db.scalar(select(User).where(User.organization_id != office.org).limit(1))
        if other is None:
            pytest.skip("No user of another organization")
        db.expunge(other)
    app.dependency_overrides[current_user] = lambda: other
    assert office.client.get(f"{API}/reports/{rep['id']}").status_code == 404
    assert office.client.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).status_code == 404
    with get_sessionmaker()() as db:
        assert db.scalar(select(ProductResearchReport.id).where(ProductResearchReport.id == uuid.UUID(rep["id"]))) is not None


# --- automatic discovery, website checks, duplicates ----------------------------------------

import httpx  # noqa: E402

from app.intelligence import discovery  # noqa: E402


def test_industries_map_to_public_map_categories() -> None:
    assert discovery.tags_for("Car dealerships") == [("shop", "car")]
    assert discovery.tags_for("Real estate agencies") == [("office", "estate_agent")]
    assert discovery.tags_for("Quantum consulting") == []


def test_overpass_query_cannot_be_injected() -> None:
    q = discovery.overpass_query('Lahore"];out;', "Pakistan", [("shop", "car")])
    assert '"^Lahoreout$"' in q and '];out;' not in q.split("\n")[2] and 'nwr["shop"="car"]["name"](around.city:15000)' in q


def test_only_named_businesses_are_kept_with_their_source() -> None:
    data = {"elements": [
        {"type": "node", "id": 1, "tags": {"name": "Example Motors", "shop": "car", "website": "examplemotors.pk", "phone": "+92 42 111 000 000;+92 300"}},
        {"type": "way", "id": 2, "tags": {"shop": "car"}},  # no name: skipped
    ]}
    (f,) = discovery.parse_elements(data, "Car dealerships", "Lahore", "Pakistan")
    assert f.company_name == "Example Motors" and f.website == "https://examplemotors.pk" and f.phone == "+92 42 111 000 000"
    assert f.source_url == "https://www.openstreetmap.org/node/1" and f.tag == "shop=car"


def test_private_addresses_are_never_fetched() -> None:
    assert not discovery.public_host("http://localhost/admin")
    assert not discovery.public_host("http://127.0.0.1:8000/")
    assert not discovery.public_host("http://169.254.169.254/latest")


def _transport(pages: dict[str, httpx.Response]) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        return pages.get(str(request.url), httpx.Response(404))

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.anyio
async def test_website_check_reads_the_title_and_respects_robots() -> None:
    ok = _transport({"https://ex.pk/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /"),
                     "https://ex.pk/": httpx.Response(200, html="<html><title> Example Motors | Lahore </title></html>")})
    r = await discovery.verify_website("https://ex.pk/", ok, check_host=False)
    assert r["reachable"] and r["title"] == "Example Motors | Lahore" and r["allowed_by_robots"]
    blocked = _transport({"https://ex.pk/robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /")})
    r = await discovery.verify_website("https://ex.pk/", blocked, check_host=False)
    assert not r["reachable"] and r["allowed_by_robots"] is False and "robots.txt" in r["error"]
    assert (await discovery.verify_website("http://127.0.0.1/", ok))["error"] == "The address is not a public website"


@pytest_db
def test_the_same_company_is_never_added_twice(office: SimpleNamespace) -> None:
    c = office.client
    rep = c.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    url = f"{API}/reports/{rep['id']}/prospects"
    assert c.post(url, json={"company_name": "Example Motors (Pvt) Ltd", "website": "https://www.examplemotors.pk"}).status_code == 201
    assert c.post(url, json={"company_name": "example motors"}).status_code == 409
    r = c.post(url, json={"company_name": "Another Name", "website": "https://examplemotors.pk/about"})
    assert r.status_code == 409 and "already in this report" in r.text


@pytest_db
def test_discovered_companies_are_scored_sourced_and_not_contacted(office: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(city: str, country: str, industry: str) -> list[discovery.Found]:
        assert (city, country) == ("Lahore", "Pakistan")
        found = discovery.Found("Example Motors", industry, city, country, "https://examplemotors.pk", "+92 42 111 000 000",
                                "https://www.openstreetmap.org/node/1", "shop=car")
        return [found, found]  # the second is a duplicate

    monkeypatch.setattr(discovery, "discover", fake)
    c = office.client
    rep = c.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    r = c.post(f"{API}/reports/{rep['id']}/discover", json={"city": "Lahore", "industry": "Car dealerships"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert (res["found"], res["added"], res["skipped_duplicates"]) == (2, 1, 1)
    (p,) = res["prospects"]
    assert p["source"] == "openstreetmap" and p["outreach_status"] == "not_contacted"
    assert p["evidence"][0]["source_url"] == "https://www.openstreetmap.org/node/1"
    assert p["breakdown"]["industry_relevance"]["points"] == 25  # Car dealerships is the seller's market
    assert p["breakdown"]["contact_reliability"]["points"] == 6  # published, but not on the company's own site


@pytest_db
def test_discovery_errors_are_explained(office: SimpleNamespace) -> None:
    rep = office.client.post(f"{API}/reports", json={"product_id": str(office.agent), "country": "Pakistan"}).json()
    r = office.client.post(f"{API}/reports/{rep['id']}/discover", json={"city": "Lahore", "industry": "Quantum consulting"})
    assert r.status_code == 503 and "No public map category" in r.text


@pytest_db
@pytest.mark.parametrize(("q", "strategy", "industry"), [
    ("Car", "vehicles", "Car rental"), ("Laptop", "computers", "Schools and colleges"),
    ("Property", "property", "Offices and companies"), ("CRM Software", "software", "Real estate agencies"),
    ("Business Website Development", "services", "Restaurants"),
])
def test_the_lead_finder_works_for_every_kind_of_product(office: SimpleNamespace, q: str, strategy: str, industry: str) -> None:
    r = office.client.get(f"{API}/discovery/suggest", params={"q": q})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["strategy"] == strategy and industry in body["industries"] and "private people are never searched" in body["note"]
    for name in body["industries"]:
        assert discovery.tags_for(name), name  # every suggestion can really be searched


@pytest_db
def test_suggestions_follow_the_catalogue_product(office: SimpleNamespace) -> None:
    r = office.client.get(f"{API}/discovery/suggest", params={"product_id": str(office.agent)})
    assert r.status_code == 200 and r.json()["industries"]
