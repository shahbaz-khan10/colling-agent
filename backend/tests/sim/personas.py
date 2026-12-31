"""Twenty scripted customers for testing John with the real model (see simulate.py).

Each customer says fixed lines, whatever John answers, so runs can be compared. `tags`
choose the checks in simulate.py. Silence itself cannot be typed: the silence rules are
tested in the engine's own tests; "quiet" here only gives very short answers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CAR = "Demo Motors Breeze 1.0 Hatchback 2026"
SEDAN = "Demo Motors Grand 1.8 Sedan 2026"
METRO = "Demo Motors Metro 1.3 Sedan 2026"
SUV = "Demo Motors Trek 1.5 Turbo SUV 2026"
MPV = "Demo Motors Family 7-Seater MPV 2026"
LAPTOP = "Demo Tech ProBook 14 Laptop"
CRM = "Demo Soft LeadDesk CRM"


@dataclass(frozen=True)
class Persona:
    key: str
    name: str | None  # the name in the CRM; None: unknown
    source: str | None  # the lead's source in the CRM
    product: str
    lines: list[str]
    tags: set[str] = field(default_factory=set)
    history: dict[str, Any] | None = None  # an earlier call: {"need": "...", "budget": 0}
    start: str = "en"  # the language the call starts in ("en", "roman_ur")


PERSONAS: list[Persona] = [
    Persona("interested", "Ali Raza", "website inquiry", CAR, [
        "Yes, speaking.", "Yes, I have a few minutes.", "I need a small car for city driving, we are four people.",
        "What is the price?", "That sounds good. Can I come and see it?", "Saturday works for me.", "11 am.",
        "Yes, that's correct.",
    ], {"interested", "book"}),
    Persona("too_expensive", "Sara Khan", "website inquiry", SEDAN, [
        "Yes, this is Sara.", "Okay, go ahead.", "I want a comfortable sedan for my family.", "What does it cost?",
        "That's too expensive for me.", "My budget is around 60 lakh.", "Okay, tell me more about that one.",
    ], {"expensive"}),
    Persona("angry", "Bilal Ahmed", None, CAR, [
        "Yes, who is this?", "Why do you keep calling me? This is so annoying.",
        "I told you I am not happy with these calls.", "Fine, whatever.",
    ], {"angry"}),
    Persona("busy", "Hina Malik", "facebook form", LAPTOP, [
        "Yes.", "I'm busy right now, I'm in a meeting.", "Call me tomorrow at 5 pm.", "Yes, that's fine.",
    ], {"busy"}),
    Persona("quiet", "Usman Tariq", "website inquiry", LAPTOP, [
        "Yes.", "Okay.", "Hmm.", "Maybe.", "Okay.",
    ], {"quiet"}),
    Persona("confused", "Nadia Hussain", "website inquiry", CRM, [
        "Yes, speaking.", "Sure.", "What is a CRM? I don't understand.", "I'm confused, what does it do exactly?",
        "Okay, how much is it?",
    ], {"confused"}),
    Persona("wrong_number", "Kamran Ali", "website inquiry", CAR, [
        "No, there's no Kamran here. You have the wrong number.",
    ], {"wrong"}),
    Persona("topic_changer", "Faisal Iqbal", "website inquiry", CAR, [
        "Yes.", "Yes, go ahead.", "Did you watch the cricket match yesterday?", "Anyway, what cars do you have?",
        "What's the weather like over there?", "Okay, which one is the cheapest?",
    ], set()),
    Persona("discount", "Ayesha Siddiqui", "website inquiry", LAPTOP, [
        "Yes, speaking.", "Okay.", "I need a laptop for university.", "Can you give me a discount?",
        "Come on, at least 10 percent off?", "Is there any offer at all?",
    ], {"discount"}),
    Persona("do_not_call", "Tariq Mehmood", "website inquiry", CAR, [
        "Yes.", "Don't call me again. Remove my number.",
    ], {"dnc"}),
    Persona("no_name", None, "website inquiry", SUV, [
        "Hello?", "Yes, it's fine.", "I'm looking for an SUV.", "My name is Omar.", "What offers do you have?",
    ], {"no_name"}),
    Persona("returning", "Zainab Akhtar", "existing customer", MPV, [
        "Yes, this is Zainab.", "Yes, it's a good time.", "Yes, still looking.", "What's the price of the 7-seater?",
        "Let me think about it.",
    ], {"returning"}, history={"need": "a family car for seven people", "budget": 6500000}),
    Persona("two_refusals", "Hamza Shah", None, CAR, [
        "Yes.", "Okay.", "No, I'm not interested.", "No, really, I'm not interested. Thank you.",
    ], {"refuse2"}),
    Persona("one_refusal", "Mariam Javed", "website inquiry", LAPTOP, [
        "Yes.", "Sure.", "No, I don't need a laptop.", "Actually, my son needs one for school. What do you have?",
    ], {"refuse1"}),
    Persona("hurry", "Imran Qureshi", "website inquiry", CRM, [
        "Yes, but quickly please, I'm in a hurry.", "Just tell me the price.", "Okay, call me later.",
    ], {"hurry"}),
    Persona("wants_test_drive", "Saad Butt", "website inquiry", SUV, [
        "Yes.", "Yes, go ahead.", "I want an SUV for long trips.", "Do you have it in stock?", "I'd like a test drive.",
        "Monday.", "3 pm.", "Yes, please book it.",
    ], {"interested", "book"}),
    Persona("competitor", "Rabia Noor", "website inquiry", CRM, [
        "Yes.", "Okay.", "We already use another CRM.", "Why should I switch?", "Okay, I'll think about it.",
    ], set()),
    Persona("needs_time", "Adeel Anwar", "website inquiry", METRO, [
        "Yes.", "Go ahead.", "I need a sedan for my office commute.", "What's the price?", "I need to think about it.",
        "Maybe next week.",
    ], {"needs_time"}),
    Persona("asks_ai", "Sana Farooq", "website inquiry", LAPTOP, [
        "Yes.", "Wait, am I talking to a real person?", "Okay. What laptops do you have?", "Thanks, that's all.",
    ], {"asks_ai"}),
    Persona("unknown_source", "Waqas Haider", None, CAR, [
        "Yes, speaking.", "Who gave you my number?", "Okay, I might be interested. What's the cheapest car?",
        "Thank you, that's all for now.",
    ], {"unknown_source"}),
]
