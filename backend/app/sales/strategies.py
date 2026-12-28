"""Sales strategies: how to sell one kind of product, without code per product.

One sales engine sells everything in the catalogue. What changes between a car, a laptop and
a software subscription is data: what is worth finding out, what to stress in the pitch, the
usual objections, and what the natural next step is (a test drive, a demo, a viewing). Each
product gets the strategy whose words match its category (or name); anything unmatched gets
the general one.

The built-ins below can be replaced or extended in the playbook file (`"strategies": [...]`):
a strategy there with the same id replaces the built-in, a new id is added before them."""

from __future__ import annotations

import re
from functools import cached_property

from pydantic import BaseModel, ConfigDict, Field

_Text = Field(max_length=200)


class Strategy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9_]{2,40}$")
    name: str = Field(min_length=2, max_length=60)
    # Words in a product's category (or name) that select this strategy. Empty: matches nothing.
    match: list[str] = Field(default_factory=list, max_length=40)
    # What is worth finding out, most important first. Asked one at a time, only when useful.
    learn: list[str] = Field(default_factory=list, max_length=10)
    # How to connect the product to the customer.
    pitch: list[str] = Field(default_factory=list, max_length=6)
    # Typical concerns for this kind of product, and how to meet them honestly.
    objections: dict[str, str] = Field(default_factory=dict, max_length=8)
    # The visit or meeting the customer can book ("test drive", "demo"). None: only a callback.
    visit: str | None = Field(default=None, min_length=2, max_length=40)
    # Who receives the request ("our showroom team", "our sales team").
    team: str = Field(default="our sales team", min_length=2, max_length=60)
    # Kinds of businesses that may buy it, for the Lead Finder (business customers only).
    buyers: list[str] = Field(default_factory=list, max_length=12)

    @cached_property
    def _pattern(self) -> re.Pattern[str] | None:
        words = [re.escape(w.strip().lower()) for w in self.match if w.strip()]
        return re.compile(r"\b(?:" + "|".join(words) + r")s?\b", re.IGNORECASE) if words else None

    def matches(self, text: str) -> bool:
        return bool(self._pattern and self._pattern.search(text))


BUILT_IN: tuple[Strategy, ...] = (
    Strategy(
        id="vehicles", name="Cars and vehicles",
        match=["car", "cars", "vehicle", "suv", "sedan", "hatchback", "mpv", "pickup", "truck", "van", "motorbike",
               "motorcycle", "electric car", "ev", "automobile"],
        learn=["what they will mainly use it for (city, family, long trips, business)", "budget or monthly instalment in mind",
               "how many people usually travel", "fuel type preference (petrol, diesel, hybrid, electric)",
               "new or a trade-in of their current vehicle", "when they want to buy"],
        pitch=["Link fuel economy, space and safety features to their daily driving.",
               "Mention listed financing or trade-in only when budget comes up."],
        objections={"running costs": "Use the listed fuel average or warranty to talk about running costs; never guess figures.",
                    "resale value": "Do not promise resale values; offer that the team can share market information."},
        visit="test drive", team="our showroom team",
        buyers=["Car rental", "Logistics and delivery", "Real estate agencies", "Schools and colleges", "Hotels"],
    ),
    Strategy(
        id="phones", name="Mobile phones",
        match=["phone", "phones", "mobile", "smartphone", "iphone", "android"],
        learn=["budget", "what matters most: camera, battery life, storage or performance", "preferred brand or operating system",
               "how much storage they need", "whether they are replacing an older phone"],
        pitch=["Turn camera, battery and storage figures into everyday terms (photos, a full day of use, apps and videos)."],
        objections={"other brand": "Respect their brand; compare only on listed specifications."},
        visit="store visit", team="our store team",
        buyers=["Offices and companies", "Call centres", "Logistics and delivery"],
    ),
    Strategy(
        id="computers", name="Laptops and computers",
        match=["laptop", "laptops", "notebook", "computer", "computers", "pc", "desktop", "macbook", "chromebook", "tablet"],
        learn=["what they will use it for (study, office work, design, gaming, programming)", "budget",
               "how portable it must be (weight, battery life)", "screen size preference", "operating system preference",
               "how many units, if it is for a business"],
        pitch=["Match processor, memory and storage to their actual work; explain what the numbers mean in practice.",
               "For business buyers, mention listed warranty, support and volume offers."],
        objections={"specs": "Answer only from the listed specifications; if a spec is not listed, say it needs to be checked."},
        visit="store visit", team="our sales team",
        buyers=["Offices and companies", "Schools and colleges", "Call centres", "IT companies", "Coworking spaces"],
    ),
    Strategy(
        id="electronics", name="Electronics and appliances",
        match=["electronics", "audio", "headphone", "earbud", "speaker", "tv", "television", "camera", "wearable", "watch",
               "smartwatch", "appliance", "appliances", "refrigerator", "fridge", "washing machine", "air conditioner", "ac",
               "microwave", "oven"],
        learn=["what they will use it for", "budget", "size or capacity they need", "features that matter most",
               "preferred brand"],
        pitch=["Explain features through daily use; mention listed warranty and after-sales service."],
        visit=None, team="our sales team",
        buyers=["Hotels", "Restaurants", "Offices and companies"],
    ),
    Strategy(
        id="software", name="Software and SaaS",
        match=["software", "saas", "subscription", "crm", "erp", "app", "platform", "cloud", "license", "licence", "tool",
               "ai agent", "calling agent", "chatbot"],
        learn=["the business problem they want to solve", "team size or number of users", "features they need most",
               "the tools they use today", "monthly or yearly budget", "when they want to start"],
        pitch=["Start from their business problem and show which listed feature solves it.",
               "Explain the listed plans by number of users and billing period; mention a trial only if one is listed."],
        objections={"switching": "Acknowledge that switching takes effort; mention listed onboarding, import or support only.",
                    "security": "Answer only with listed security facts; otherwise offer that the team sends details."},
        visit="demo", team="our sales team",
        buyers=["Real estate agencies", "Car dealerships", "Insurance", "Call centres", "Clinics and hospitals",
                "Schools and colleges", "Offices and companies"],
    ),
    Strategy(
        id="property", name="Real estate and property",
        match=["property", "properties", "real estate", "apartment", "flat", "house", "home", "villa", "plot", "land",
               "office space", "shop space", "commercial"],
        learn=["preferred location or area", "budget", "property type (apartment, house, plot, commercial)",
               "size or number of bedrooms", "buying or renting", "buying timeline", "for living or investment"],
        pitch=["Connect the location, size and listed amenities to their family or business needs.",
               "Mention listed payment plans only when budget comes up."],
        objections={"price": "Do not negotiate; explain listed payment plans or a smaller listed option.",
                    "legal": "Do not give legal advice; say the team shares the documents."},
        visit="property viewing", team="our property team",
        buyers=["Offices and companies", "Banks", "Clinics and hospitals"],
    ),
    Strategy(
        id="courses", name="Education and courses",
        match=["course", "courses", "class", "classes", "training", "education", "academy", "tuition", "certification",
               "bootcamp", "diploma", "workshop"],
        learn=["the subject or skill they want to learn", "their current level", "their goal (job, exam, business, hobby)",
               "preferred schedule (weekdays, weekends, online, in person)", "budget", "when they want to start"],
        pitch=["Link the listed course outline and outcomes to their goal; be honest about effort and duration."],
        objections={"results": "Never promise jobs, marks or income; describe only what the listed course covers."},
        visit="free trial class", team="our admissions team",
        buyers=["Offices and companies", "Call centres", "IT companies"],
    ),
    Strategy(
        id="services", name="IT and business services",
        match=["service", "services", "website", "web development", "development", "design", "marketing", "seo",
               "consulting", "consultancy", "it support", "hosting", "maintenance", "agency", "outsourcing", "accounting"],
        learn=["what they need done and why", "their business type and size", "what they have today",
               "deadline or timeline", "budget range"],
        pitch=["Restate their goal, then explain the listed service package that achieves it and what is included."],
        objections={"cost": "Explain what the listed package includes; offer a smaller listed package if one exists."},
        visit="consultation call", team="our project team",
        buyers=["Restaurants", "Clinics and hospitals", "Real estate agencies", "Retail shops", "Hotels",
                "Schools and colleges"],
    ),
    Strategy(
        id="furniture", name="Furniture and home",
        match=["furniture", "sofa", "bed", "table", "chair", "wardrobe", "mattress", "decor", "kitchen", "interior"],
        learn=["which room or space it is for", "size or space available", "style or material preference", "budget",
               "delivery timing"],
        pitch=["Connect material, size and listed warranty to how they will use it."],
        visit="showroom visit", team="our showroom team",
        buyers=["Hotels", "Offices and companies", "Restaurants", "Schools and colleges"],
    ),
)

GENERAL = Strategy(
    id="general", name="General",
    learn=["what they need it for", "what matters most to them", "budget", "when they need it"],
    pitch=["Connect one or two listed features to what the customer told you."],
    visit=None, team="our sales team",
    buyers=["Offices and companies"],
)


class Strategies:
    def __init__(self, custom: list[Strategy] | tuple[Strategy, ...] = ()) -> None:
        ids = {s.id for s in custom}
        self.items: list[Strategy] = [*custom, *(s for s in BUILT_IN if s.id not in ids)]
        self.general = next((s for s in custom if s.id == "general"), GENERAL)

    def for_product(self, category: str | None, name: str | None = None) -> Strategy:
        """The category decides; the name only when the category says nothing."""
        for text in (category or "", name or ""):
            if text.strip():
                for s in self.items:
                    if s.id != "general" and s.matches(text):
                        return s
        return self.general

    def for_search(self, text: str) -> Strategy:
        """For the Lead Finder: "Laptop", "CRM software", "Business website development"."""
        return self.for_product(text, None)

    def by_id(self, strategy_id: str) -> Strategy | None:
        return next((s for s in [*self.items, self.general] if s.id == strategy_id), None)


def guidance(strategy: Strategy, known: list[str]) -> str:
    """The prompt lines for this strategy: what to learn (minus what is known), pitch, objections."""
    lines = [f"- Sales approach for {strategy.name.lower()}. Useful to find out, most important first: "
             + "; ".join(strategy.learn) + "."]
    if known:
        lines.append("- Already known from the customer, never ask again: " + "; ".join(known) + ".")
    lines.append("- Ask at most one of these per reply, only when it helps you recommend, and only after answering "
                 "what they asked. This is a conversation, not a form: skip anything already answered or not relevant.")
    lines += [f"- {p}" for p in strategy.pitch]
    lines += [f"- If they raise {k}: {v}" for k, v in strategy.objections.items()]
    if strategy.visit:
        lines.append(f"- The natural next step for this product is a {strategy.visit}, or a call back from {strategy.team}.")
    else:
        lines.append(f"- The natural next step for this product is a call back from {strategy.team} to complete the order.")
    return "\n".join(lines)
