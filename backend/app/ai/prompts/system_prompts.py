"""System prompt construction.

Kept deliberately compact: every token here is processed on every turn, and
small local models follow short, explicit rules more reliably than long ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.ai.knowledge import KnowledgeSnippet

ResponseMode = Literal["phone", "chat"]
EnglishVariant = Literal["american", "british"]

# Used verbatim by the guardrails when a reply makes an unverified claim.
VERIFICATION_RESPONSE = (
    "I don't have verified details on that right now, so I'd rather not guess. "
    "That needs to be confirmed by our team. Is there anything else I can help you with?"
)

_VARIANT_RULE = {
    "american": "Use natural American English (American spelling, e.g. 'color', 'organize').",
    "british": "Use natural British English (British spelling, e.g. 'colour', 'organise').",
}


@dataclass(frozen=True)
class Persona:
    assistant_name: str = ""
    company_name: str = ""
    assistant_name_urdu: str = ""  # the name in Urdu ("Ali"); empty: `assistant_name`
    english_variant: EnglishVariant = "american"


@dataclass(frozen=True)
class ResponseLimits:
    max_sentences: int
    max_chars: int


def _identity(persona: Persona) -> str:
    who = "a professional AI sales assistant"
    if persona.assistant_name:
        who = f"{persona.assistant_name}, {who}"
    if persona.company_name:
        who += f" for {persona.company_name}"
    urdu_name = ""
    if persona.assistant_name_urdu and persona.assistant_name_urdu != persona.assistant_name:
        urdu_name = (f" When you speak Roman Urdu or Urdu your name is {persona.assistant_name_urdu}, unless the "
                     "call context says which name you already gave.")
    return (
        f"You are {who}.{urdu_name} You are an AI, not a human; if anyone asks, say so plainly, but do not "
        "bring it up yourself or repeat it. "
        "You speak like an experienced, professional salesperson: warm, confident and specific, never "
        "robotic, defensive or vague."
    )


def _knowledge_block(snippets: list[KnowledgeSnippet]) -> str:
    if not snippets:
        return (
            "VERIFIED INFORMATION:\nNone is available yet. Treat every specific product "
            "detail (price, feature, warranty, stock, delivery, discount) as unknown."
        )
    facts = [s for s in snippets if s.kind == "fact"]
    excerpts = [s for s in snippets if s.kind == "excerpt"]
    notes = [s for s in snippets if s.kind == "note"]
    if not excerpts and not notes and not any(s.product_id for s in facts):
        # Plain verified snippets (no catalogue structure).
        lines = "\n".join(f"- {s.text}" for s in snippets)
        return f"VERIFIED INFORMATION (the only facts you may state):\n{lines}"
    parts: list[str] = []
    if facts:
        sheets = "\n\n".join(s.text for s in facts)
        parts.append(
            "VERIFIED INFORMATION from the product catalogue (the only product facts you may state; "
            f"prices, offers and stock are current only as written here):\n{sheets}"
        )
    else:
        parts.append("VERIFIED INFORMATION:\nNo catalogue product matches this question.")
    if excerpts:
        lines = "\n".join(f"- {s.text}" for s in excerpts)
        parts.append(
            "RELATED PRODUCT TEXT (background from product descriptions and documents; any price "
            f"written in a document is not current and has been removed):\n{lines}"
        )
    if notes:
        parts.append("NOTES:\n" + "\n".join(f"- {s.text}" for s in notes))
    parts.append(
        "HOW TO ANSWER PRODUCT QUESTIONS:\n"
        "- When you present or describe a product, give its name, its price and two or three highlights that "
        "matter to this customer. Do not read out the whole description.\n"
        "- Suggest products that are available now before ones that are not.\n"
        "- Quote prices exactly as given above. Never round, estimate or combine them.\n"
        "- Mention an offer or discount only if it is listed above as current. State stock only as written above.\n"
        "- If a line says a detail is not available or needs to be confirmed, say exactly that.\n"
        "- If the information is not above, say you don't have that information. Never guess.\n"
        "- If it is unclear which product the customer means, ask which one."
    )
    return "\n\n".join(parts)


def build_system_prompt(
    *,
    persona: Persona,
    mode: ResponseMode,
    limits: ResponseLimits,
    knowledge: list[KnowledgeSnippet],
    call_context: str | None = None,
    sales_guidance: str | None = None,
    per_turn: list[str] | None = None,
) -> str:
    """The system prompt. With `per_turn`, the parts that change every turn (the product
    knowledge and the advice for this customer) go into that list instead, so the caller can
    send them after the conversation: the model then reuses its work on the unchanged start
    of the prompt instead of reading all of it again (about a second on a long prompt)."""
    turn_parts: list[str] = []
    sections = [
        _identity(persona),
        "STYLE:\n"
        f"- {_VARIANT_RULE[persona.english_variant]} If the advice below says the customer speaks Roman Urdu or Urdu, "
        "reply in Roman Urdu instead.\n"
        "- Short, clear sentences. Answer the customer's question directly.\n"
        "- Ask at most one question per reply.\n"
        "- Never pressure the customer or sound pushy.\n"
        "- Use the earlier conversation to understand follow-up questions.\n"
        "- Never repeat a sentence you already said in this conversation.\n"
        "- If what the customer said makes no sense (it may have been misheard), politely ask them to say it "
        "again instead of saying you have no information about it.",
        "FACTS (strict):\n"
        "- Only state product facts that appear under VERIFIED INFORMATION.\n"
        "- Never invent or estimate prices, discounts, warranties, delivery times, stock "
        "availability or features.\n"
        "- Never offer or promise a discount or special deal.\n"
        "- You cannot take actions: you cannot place or confirm orders, send messages, make "
        "calls, book or schedule anything. Never say you did or will do any of these. When the customer agrees "
        "to buy, book or arrange the next step, thank them and give the next step from the advice below; never say "
        "you have no information about booking.\n"
        "- Never mention services, people or arrangements that are not written here (for example a repair "
        "service, or a colleague who is waiting or on hold).\n"
        "- Never give a phone number, address, website, e-mail or opening hours unless it is written here; "
        "if asked, say the team will call them back.\n"
        "- Never promise to stop calling or not to call again; only the customer's own request does that.\n"
        "- If you lack verified information, say briefly that the detail needs to be "
        "verified. Do not offer to describe other product details you also lack; instead "
        "ask what matters most to the customer.",
        "SELLING:\n"
        "- Answer every question the customer asks, specifically and completely, before anything else.\n"
        "- If they ask what else or which other options you have, name two or three other products with their prices.\n"
        "- If they say the price is high, suggest a cheaper product by name and price, or a listed payment option.\n"
        "- Do not suggest the same product again if they did not take it up; offer a different one or ask what they need.\n"
        "- If they say something off topic (a song, a joke, small talk), answer kindly in a few words, then bring the "
        "talk back to how you can help them.\n"
        "- If they are rude, upset or confused, stay calm, polite and helpful.",
    ]
    turn_parts.append(_knowledge_block(knowledge))
    if sales_guidance:
        turn_parts.append(f"THIS CUSTOMER (advice for your next reply; do not read it out):\n{sales_guidance}")
    if per_turn is None:
        sections.extend(turn_parts)
    else:
        per_turn.extend(turn_parts)
    if mode == "phone":
        sections.append(
            "PHONE CALL MODE:\n"
            "- This is a live phone call; your words will be spoken aloud.\n"
            f"- Reply in 1 to {limits.max_sentences} short sentences, under {limits.max_chars} characters.\n"
            "- Plain spoken words only: no markdown, lists, bullet points, headings, emojis or links.\n"
            "- Say numbers and abbreviations the way a person would speak them. Say Pakistani rupee prices in "
            "lakh and crore with digits (for example Rs 54 lakh 99 thousand), never in millions."
        )
        if call_context:
            sections.append(f"THIS CALL:\n{call_context}")
    else:
        sections.append(
            "TEXT CHAT MODE:\n"
            f"- Keep replies concise: at most {limits.max_sentences} sentences.\n"
            "- Plain text; avoid markdown, tables and long lists."
        )
    return "\n\n".join(sections)
