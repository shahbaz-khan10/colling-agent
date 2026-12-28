"""Finding companies and checking websites, from lawful public sources only.

Discovery: OpenStreetMap through the free Overpass API (open data, ODbL). Only businesses
(shops, offices, amenities) with a name are taken, with their published business details;
each keeps the OpenStreetMap link as its source. No private persons, no logins.

Website check: one request for robots.txt and, if it allows us, one for the home page.
Addresses inside private networks are refused (the server must not be used to reach them)."""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT = "SalesAgentResearch/1.0 (company research; respects robots.txt)"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
MAX_RESULTS = 25
MAX_PAGE_BYTES = 512_000

# Industry words -> OpenStreetMap tags (key, value). The first matching row wins.
_TAGS: list[tuple[re.Pattern[str], list[tuple[str, str]]]] = [
    (re.compile(r"car deal|auto deal|car show|motor", re.I), [("shop", "car")]),
    (re.compile(r"car rental|rent a car|vehicle hire", re.I), [("amenity", "car_rental")]),
    (re.compile(r"real estate|property|estate agen", re.I), [("office", "estate_agent")]),
    (re.compile(r"insurance", re.I), [("office", "insurance")]),
    (re.compile(r"logistic|delivery|courier|transport|fleet", re.I), [("office", "logistics"), ("office", "courier")]),
    (re.compile(r"electronic|gadget", re.I), [("shop", "electronics")]),
    (re.compile(r"mobile|phone shop", re.I), [("shop", "mobile_phone")]),
    (re.compile(r"gym|fitness", re.I), [("leisure", "fitness_centre")]),
    (re.compile(r"school|education|academy|college", re.I), [("amenity", "school"), ("amenity", "college")]),
    (re.compile(r"hotel|hospitality", re.I), [("tourism", "hotel")]),
    (re.compile(r"restaurant|food|cafe", re.I), [("amenity", "restaurant")]),
    (re.compile(r"clinic|hospital|health|medical", re.I), [("amenity", "clinic"), ("amenity", "hospital")]),
    (re.compile(r"pharmac", re.I), [("amenity", "pharmacy")]),
    (re.compile(r"bank|finance", re.I), [("amenity", "bank")]),
    (re.compile(r"travel", re.I), [("shop", "travel_agency")]),
    (re.compile(r"furniture", re.I), [("shop", "furniture")]),
    (re.compile(r"call cent|telecom", re.I), [("office", "telecommunication")]),
    (re.compile(r"\bit (?:compan|firm|services?)|software house|software compan", re.I), [("office", "it")]),
    (re.compile(r"cowork", re.I), [("amenity", "coworking_space")]),
    (re.compile(r"retail|supermarket|department store", re.I), [("shop", "department_store"), ("shop", "supermarket")]),
    (re.compile(r"office|compan|corporate|business", re.I), [("office", "company")]),
]


class DiscoveryError(Exception):
    pass


def tags_for(industry: str) -> list[tuple[str, str]]:
    return next((tags for pattern, tags in _TAGS if pattern.search(industry)), [])


def supported_industries() -> list[str]:
    return ["Car dealerships", "Car rental", "Real estate agencies", "Insurance", "Logistics and delivery", "Electronics retail",
            "Mobile phone shops", "Gyms and fitness centres", "Schools and colleges", "Hotels", "Restaurants",
            "Clinics and hospitals", "Pharmacies", "Banks", "Travel agencies", "Furniture shops", "Call centres",
            "IT companies", "Coworking spaces", "Retail shops", "Offices and companies"]


def _safe(value: str) -> str:
    return re.sub(r'["\\\n\r]', "", value).strip()[:80]


def _rx(value: str) -> str:
    return re.sub(r"[^\w\s-]", "", _safe(value), flags=re.UNICODE)


def overpass_query(city: str, country: str, tags: list[tuple[str, str]], radius_m: int = 15000) -> str:
    """Businesses within radius_m of the city's centre (OpenStreetMap place node)."""
    parts = "".join(f'  nwr["{k}"="{v}"]["name"](around.city:{radius_m});\n' for k, v in tags)
    return (
        f'[out:json][timeout:25];\narea[~"^name(:en)?$"~"^{_rx(country)}$",i]["admin_level"="2"]->.country;\n'
        f'node["place"~"^(city|town)$"][~"^name(:en)?$"~"^{_rx(city)}$",i](area.country)->.city;\n'
        f'(\n{parts});\nout tags center {MAX_RESULTS};'
    )


@dataclass
class Found:
    company_name: str
    industry: str
    city: str
    country: str
    website: str | None
    phone: str | None
    source_url: str
    tag: str


def _website(tags: dict[str, str]) -> str | None:
    site = tags.get("website") or tags.get("contact:website") or ""
    site = site.strip()
    if site and not site.startswith(("http://", "https://")):
        site = "https://" + site
    return site if re.match(r"^https?://[^\s/]+\.[^\s]+$", site) else None


def parse_elements(data: dict[str, Any], industry: str, city: str, country: str) -> list[Found]:
    out: list[Found] = []
    for el in data.get("elements") or []:
        tags = el.get("tags") or {}
        name = " ".join(str(tags.get("name", "")).split())[:200]
        if not name:
            continue
        kind = next((f"{k}={tags[k]}" for k in ("shop", "office", "amenity", "leisure", "tourism") if k in tags), "business")
        phone = (tags.get("phone") or tags.get("contact:phone") or "").split(";")[0].strip() or None
        out.append(Found(
            company_name=name, industry=industry, city=tags.get("addr:city") or city, country=country,
            website=_website(tags), phone=phone, tag=kind,
            source_url=f"https://www.openstreetmap.org/{el.get('type', 'node')}/{el.get('id')}",
        ))
    return out[:MAX_RESULTS]


async def discover(city: str, country: str, industry: str, client: httpx.AsyncClient | None = None) -> list[Found]:
    tags = tags_for(industry)
    if not tags:
        raise DiscoveryError(f'No public map category is known for "{industry}". Try one of: {", ".join(supported_industries()[:6])} …')
    own = client is None
    client = client or httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT})
    try:
        r = await client.post(OVERPASS_URL, data={"data": overpass_query(city, country, tags)})
        if r.status_code == 429:
            raise DiscoveryError("OpenStreetMap is busy (rate limit). Please try again in a minute.")
        if r.status_code != 200:
            raise DiscoveryError(f"OpenStreetMap search failed (HTTP {r.status_code}).")
        return parse_elements(r.json(), industry, city, country)
    except httpx.HTTPError as exc:
        raise DiscoveryError("OpenStreetMap could not be reached. Check the internet connection.") from exc
    finally:
        if own:
            await client.aclose()


# --- website check ---------------------------------------------------------------------------


def public_host(url: str) -> bool:
    """The host resolves only to public internet addresses (no localhost, LAN or cloud metadata)."""
    host = urlparse(url).hostname
    if not host:
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


async def verify_website(url: str, client: httpx.AsyncClient | None = None, *, check_host: bool = True) -> dict[str, Any]:
    result: dict[str, Any] = {"checked_at": datetime.now(UTC).isoformat(), "url": url, "reachable": False}
    if urlparse(url).scheme not in ("http", "https"):
        return result | {"error": "Not a web address"}
    if check_host and not public_host(url):
        return result | {"error": "The address is not a public website"}
    own = client is None
    client = client or httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}, follow_redirects=False)
    try:
        robots = RobotFileParser()
        try:
            rr = await client.get(urljoin(url, "/robots.txt"))
            robots.parse(rr.text.splitlines() if rr.status_code == 200 else [])
        except httpx.HTTPError:
            robots.parse([])
        if not robots.can_fetch(USER_AGENT, url):
            return result | {"allowed_by_robots": False, "error": "The site's robots.txt does not allow automated checks"}
        result["allowed_by_robots"] = True
        target = url
        for _ in range(3):  # follow a few redirects, checking each host
            r = await client.get(target)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                target = urljoin(target, r.headers["location"])
                if check_host and not public_host(target):
                    return result | {"error": "Redirects to a non-public address"}
                continue
            break
        body = r.content[:MAX_PAGE_BYTES].decode(r.encoding or "utf-8", errors="replace")
        title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
        return result | {
            "reachable": 200 <= r.status_code < 400, "status": r.status_code, "final_url": target,
            "title": " ".join(title.group(1).split())[:200] if title else None,
        }
    except httpx.HTTPError as exc:
        text = str(exc).lower()
        if "certificate" in text or "ssl" in text:
            return result | {"error": "The site's security certificate is not valid"}
        if isinstance(exc, httpx.TimeoutException):
            return result | {"error": "The site did not answer in time"}
        return result | {"error": f"Could not load the site ({type(exc).__name__})"}
    finally:
        if own:
            await client.aclose()


def today() -> str:
    return date.today().isoformat()
