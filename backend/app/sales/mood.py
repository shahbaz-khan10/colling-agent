"""How the customer sounds right now, and how the next reply adapts to it.

Read from the customer's latest words (and the one before, for anger that lingers) by fixed
patterns, never by the model, so the same words always give the same advice:

- interested: short replies, move to the next step quickly
- confused: simple words and one example
- angry: apologise, stop offering, offer a person or a call back
- hurried: one sentence, then offer a call back"""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence

from app.sales.language import understood


class Mood(str, enum.Enum):
    NEUTRAL = "neutral"
    INTERESTED = "interested"
    CONFUSED = "confused"
    ANGRY = "angry"
    HURRIED = "hurried"


_ANGRY = re.compile(
    r"\b(?:annoy\w*|irritat\w*|angry|furious|ridiculous|nonsense|rubbish|stupid|waste of (?:my )?time|"
    r"how did you get my number|stop bothering|leave me alone|fed up|sick of|again and again|enough|shut up|"
    r"what the hell|damn|harass\w*|why do you keep|keep calling|not happy|unhappy|upset|fine,? whatever)\b",
    re.IGNORECASE,
)
_HURRIED = re.compile(
    r"\b(?:quick(?:ly)?|hurry|in a rush|rushing|short of time|only (?:have|got) a (?:minute|second)|"
    r"make it (?:quick|fast|short)|be quick|get to the point|one minute|two minutes|no time|running late)\b",
    re.IGNORECASE,
)
_CONFUSED = re.compile(
    r"\b(?:i don'?t understand|don'?t get it|what do you mean|what does (?:that|it|this) mean|confus\w*|"
    r"not sure what|can you explain|explain (?:that|it|again)|i'?m lost|what is (?:a |an )?\w+\?|meaning of|"
    r"in simple (?:words|terms)|didn'?t understand)\b",
    re.IGNORECASE,
)
_INTERESTED = re.compile(
    r"\b(?:sounds (?:good|great|interesting|nice)|i(?:'m| am) interested|interested in|i like (?:it|that)|"
    r"tell me more|that'?s (?:great|perfect|nice)|i want (?:it|to buy|one)|how (?:do|can) i (?:get|buy|book)|"
    r"can i (?:come|see|book|visit|try)|let'?s do it|i'?d like (?:to|one|it))\b",
    re.IGNORECASE,
)


def detect(text: str, earlier: Sequence[str] = ()) -> Mood:
    """`earlier`: the customer's previous messages, newest last."""
    text, earlier = understood(text), [understood(e) for e in earlier]
    # Anger lasts: once upset in this call, no selling until they show interest again.
    if _ANGRY.search(text) or (any(_ANGRY.search(e) for e in earlier[-3:]) and not _INTERESTED.search(text)):
        return Mood.ANGRY
    if _HURRIED.search(text):
        return Mood.HURRIED
    if _CONFUSED.search(text):
        return Mood.CONFUSED
    if _INTERESTED.search(text):
        return Mood.INTERESTED
    return Mood.NEUTRAL


ADVICE = {
    Mood.INTERESTED: "They sound interested: keep it short and offer the next step now.",
    Mood.CONFUSED: "They sound confused: use simple words, explain with one short example, then check it is clear.",
    Mood.ANGRY: "They sound upset: apologise sincerely first. Do not offer or sell anything now. "
    "Offer that a colleague can call them back, or ask if they would rather end the call.",
    Mood.HURRIED: "They are in a hurry: answer in one short sentence, then offer to call back at a better time.",
}
