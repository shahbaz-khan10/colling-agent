"""Requests that must not depend on a language model: "let me talk to a person"
and "stop calling me". Matched on clear phrasings only; anything ambiguous goes
to the AI as usual."""

from __future__ import annotations

import enum
import re

from app.sales.language import understood


class Intent(str, enum.Enum):
    HUMAN = "human"
    STOP_CALLING = "stop_calling"


_PERSON = (
    r"(?:(?:a|an|the|your|some|any|one of your)\s+)?(?:(?:real|live|actual|human|sales|customer|support|service)\s+)*"
    r"(?:person|human(?:\s+being)?|agent|representative|rep|operator|manager|supervisor|colleague|staff|someone|"
    r"somebody|advisor|team member)"
)
_HUMAN = re.compile(
    rf"\b(?:speak|talk|chat)(?:ing)?\s+(?:to|with)\s+{_PERSON}\b"
    rf"|\b(?:connect|transfer|put|pass|switch)\s+me\s+(?:(?:over|through)\s+)?(?:to|with)\s+{_PERSON}\b"
    rf"|\b(?:get|give|find)\s+me\s+{_PERSON}\b"
    r"|\b(?:transfer|forward)\s+(?:me|(?:this|the|my)\s+call)\b"
    r"|^\W*(?:(?:a|real|live|human)\s+)*(?:human|operator|representative|agent|real person)(?:\s+please)?\W*$",
    re.IGNORECASE,
)
# "I'm already talking to a person", "I don't want to talk to anyone", "can I speak to a person later?"
_NOT_HUMAN = re.compile(
    r"\b(?:don'?t|do not|didn'?t|won'?t|no need to|not|never|without|rather not|am i|are we|was|were|already)\b"
    r"[^.?!]{0,25}\b(?:speak|talk|chat|connect|transfer|put|pass|switch)",
    re.IGNORECASE,
)

# "I need to talk to someone at home first" is about their own family, not about us.
_OWN_PEOPLE = re.compile(
    r"\b(?:someone|somebody)\s+(?:else\s+)?(?:first|at home|at work|in my|about (?:it|this) first)\b|\bbefore i (?:decide|buy|order)\b",
    re.IGNORECASE,
)

_STOP = re.compile(
    r"\b(?:don'?t|do not|never|stop|quit)\s+(?:ever\s+)?(?:call(?:ing)?|phon(?:e|ing)|ring(?:ing)?|contact(?:ing)?)"
    r"\s+(?:me|us|here|this (?:number|phone))\b(?P<rest>[^.?!]*)"
    r"|\b(?:take|remove|delete)\s+(?:me|us|my (?:phone )?number|this number)\s+(?:off|from)\b"
    r"|\b(?:put|add)\s+(?:me|us|my number)\s+(?:on|to)\s+(?:the|your)\s+do[- ]not[- ]call\b"
    r"|\bno more calls\b",
    re.IGNORECASE,
)
# "Don't call me before five" is about the time of day, not a refusal.
_ONLY_A_TIME = re.compile(
    r"\b(?:before|after|until|till|at|on|between|during|today|tomorrow|tonight|now|this (?:morning|afternoon|evening|week)|in the)\b",
    re.IGNORECASE,
)


_OFFERS_PERSON = re.compile(
    r"\b(?:speak|talk|connect|transfer|put)\b[^.?!]{0,40}\b(?:person|human|colleague|team|someone|representative|them)\b[^.?!]*\?",
    re.IGNORECASE,
)
_YES = re.compile(r"^\W*(?:yes|yeah|yep|sure|okay|ok|please do|of course|definitely|absolutely)\b(?P<rest>.*)$", re.IGNORECASE | re.DOTALL)


def accepts_person(reply: str, answer: str) -> bool:
    """The AI's last words offered a person, and the customer simply said yes."""
    last = re.split(r"(?<=[.!?])\s+", reply.replace("’", "'").strip())[-1]
    yes = _YES.match(understood(answer))
    return bool(_OFFERS_PERSON.search(last) and yes and len(yes.group("rest").split()) <= 6 and not re.search(
        r"\b(?:but|no|not|don't|later|first|what|how|when|which)\b", yes.group("rest"), re.IGNORECASE
    ))


def detect(text: str) -> Intent | None:
    text = understood(text)  # Roman Urdu reads as its English hints: "call mat karo" -> "don't call me."
    stop = _STOP.search(text)
    if stop and not _ONLY_A_TIME.search(stop.group("rest") or ""):
        return Intent.STOP_CALLING
    if _HUMAN.search(text) and not _NOT_HUMAN.search(text) and not _OWN_PEOPLE.search(text):
        return Intent.HUMAN
    return None
