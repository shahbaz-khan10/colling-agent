"""How to find customers: from authorised public sources, by a person, with sources recorded.

Built from the profile by rules, so it never contains anything the profile does not."""

from __future__ import annotations

from typing import Any

from app.intelligence.profile import Profile

# Official company registries we can name with confidence; other countries get a general line.
REGISTRIES = {
    "pakistan": "SECP company name search (Securities and Exchange Commission of Pakistan)",
    "united kingdom": "Companies House (free official register and API)",
    "india": "Ministry of Corporate Affairs company master data",
    "united states": "the Secretary of State business search of each state",
    "united arab emirates": "the business registry of each emirate's Department of Economy",
    "saudi arabia": "the Ministry of Commerce commercial register",
}

SOURCES = [
    {"name": "Company websites", "use": "About, services, branches, careers and contact pages, read by a person",
     "rules": "Respect robots.txt and the site's terms; no automated copying of whole sites"},
    {"name": "Official company registry", "use": "Confirms that the company exists, its legal name and status",
     "rules": "Use the public search or the official API only"},
    {"name": "Chambers of commerce and trade associations", "use": "Public member directories by industry and city",
     "rules": "Only lists that are published openly"},
    {"name": "OpenStreetMap", "use": "Businesses by category and city (free Overpass API)",
     "rules": "Attribute OpenStreetMap; keep the request rate low"},
    {"name": "Public job adverts on company careers pages", "use": "Hiring for the roles the product supports can show a need",
     "rules": "Use the advert text as evidence, not the people in it"},
    {"name": "News and press releases", "use": "Growth, new branches, new projects", "rules": "Record the article link and date"},
    {"name": "Business profiles on LinkedIn or Google", "use": "View a company page by hand to check size and activity",
     "rules": "No automated collection: their terms forbid it. The Google Places API is paid and needs your approval"},
]

COLLECT = [
    "Company name, industry, city and country",
    "Size range (employees) from the company's own pages or the registry",
    "Official website",
    "A published business contact only (main phone line, general e-mail or contact form) with the page it is on",
    "Evidence of a possible need: what was seen, the link, and the date",
]

NEVER_COLLECT = [
    "Private persons' phone numbers, personal e-mail addresses or home addresses",
    "Anything behind a login, paywall or CAPTCHA",
    "Contact details guessed or made up (for example name@company.com patterns)",
    "Data bought from lists whose consent is unknown",
]

COMPLIANCE = [
    "Nobody is contacted in this phase: prospects are saved as 'not contacted'.",
    "Before any future call, check the Do Not Call list (the system flags matching numbers) and the calling hours.",
    "Future outreach must record the legal basis or consent, honour every opt-out at once, and say who is calling.",
    "Every finding keeps its source; findings without one are marked unverified and earn no points.",
]


def build_strategy(profile: Profile, country: str) -> dict[str, Any]:
    s = profile.sections
    industries = [i["value"] for i in s["industries"]]
    places = [i["value"] for i in s["locations"]] or [country]
    searches = [f"{ind} in {place}" for ind in industries[:4] for place in places[:3]]
    registry = REGISTRIES.get(country.strip().lower(), f"the official company registry of {country}")
    signals = [f"Public sign of: {p['value']}" for p in s["customer_problems"][:5]]
    signals += [f"Job adverts for {d['value']} roles" for d in s["departments"][:3]]
    signals.append("News of growth, new branches or new projects")
    return {
        "industries_to_search": industries,
        "keywords": profile.keywords,
        "example_searches": searches[:12],
        "sources": [{**src, "name": f"{src['name']}: {registry}"} if src["name"] == "Official company registry" else src for src in SOURCES],
        "information_to_collect": COLLECT,
        "never_collect": NEVER_COLLECT,
        "evidence_of_need": signals,
        "compliance": COMPLIANCE,
    }
