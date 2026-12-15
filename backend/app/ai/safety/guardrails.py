"""Output guardrails and spoken-response shaping.

The prompt tells the model the rules; this module enforces the most
important ones on what the model actually produced, sentence by sentence,
so the same policy works for complete replies and for streamed replies
(where each finished sentence is checked before it is sent on, e.g. to TTS).

Policy: sentences are emitted in order until one breaks a rule. That
sentence and everything after it are dropped and replaced by the standard
verification response. Length limits stop the reply at a sentence boundary.

These are pattern checks, not a guarantee. They catch the common
failure modes (made-up prices, promised discounts, claimed actions) and
log every trigger so prompts can be improved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.ai.prompts import VERIFICATION_RESPONSE

# --- text cleanup -------------------------------------------------------------

_CODE_FENCE = re.compile(r"```.*?```", re.S)
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_LIST_MARKER = re.compile(r"^\s*(?:[-*•+]|\d{1,2}[.)])\s+", re.M)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|`)(?=\S)(.+?)(?<=\S)\1")
_STRAY_MD = re.compile(r"[*`#>|]")
_EMOJI = re.compile(
    "[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff\U0000fe0f\U0000200d]"
)
_SPACES = re.compile(r"\s+")


def to_plain_speech(text: str) -> str:
    """Remove markdown, links, emojis and layout so the text reads as speech."""
    text = _CODE_FENCE.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _HEADING.sub("", text)
    text = _LIST_MARKER.sub("", text)
    for _ in range(2):
        text = _EMPHASIS.sub(r"\2", text)
    text = _STRAY_MD.sub("", text)
    text = _EMOJI.sub("", text)
    return _SPACES.sub(" ", text).strip()


# A sentence ends at . ! ? … (plus closing quotes/brackets) followed by
# whitespace, or at a line break (list items, paragraphs).
# Closing quotes/brackets stay with their sentence (two fixed-width lookbehinds).
_BOUNDARY = re.compile(r"(?:(?<=[.!?…])|(?<=[.!?…][\"')\]]))\s+|\n+")


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _BOUNDARY.split(text) if s and s.strip()]


# --- claim checks -------------------------------------------------------------

_NEGATION = re.compile(
    r"\b(?:not|no|never|can't|cannot|can not|don't|do not|won't|unable|haven't|have not|"
    r"isn't|aren't|wouldn't|couldn't|unsure|verify|verified|confirm whether|check whether)\b",
    re.I,
)

# Rules that apply only when no verified knowledge was supplied.
_UNVERIFIED_ONLY = {
    "price": re.compile(
        r"[$£€]\s?\d|\b\d[\d,]*(?:\.\d+)?\s?(?:dollars?|pounds?|euros?|usd|gbp|eur|bucks|cents?|pence)\b"
        r"|\b(?:costs?|priced at|price is)\s+(?:about\s+|around\s+|just\s+)?\d",
        re.I,
    ),
    "warranty": re.compile(r"\b\d+[- ](?:year|month|day)s?\s+(?:warranty|guarantee)\b", re.I),
    "stock": re.compile(
        r"\b(?:in stock|available (?:now|today|immediately)|ready to ship|ships? (?:today|tomorrow|within))\b",
        re.I,
    ),
}

# Rules that always apply (the agent can never do these, verified data or not).
_ALWAYS = {
    "discount": re.compile(
        r"\b(?:\d+\s?%|\d+\s?percent)\s+(?:off|discount)\b"
        r"|\b(?:i|we)(?:'ll| will| can| could)\s+(?:give|offer|get)\s+you\s+(?:a\s+|an\s+)?"
        r"(?:special\s+|exclusive\s+)?(?:discount|deal|special price|promo|coupon)",
        re.I,
    ),
    "action_claim": re.compile(
        r"\bi(?:'ve| have| just)\s+(?:just\s+)?(?:placed|processed|submitted|sent|emailed|texted|"
        r"scheduled|booked|confirmed|called|ordered|reserved|charged|refunded|cancel(?:l)?ed|"
        r"applied|added|updated)\b"
        r"|\b(?:your|the)\s+(?:order|purchase|booking|appointment)\s+(?:has been|is|was)\s+"
        r"(?:confirmed|placed|processed|booked|scheduled|complete|completed)\b"
        r"|\bi(?:'ll| will)\s+(?:go ahead and\s+)?(?:send|email|text|call|book|schedule|place|"
        r"process|confirm|reserve|charge|refund)\b",
        re.I,
    ),
}


def check_sentence(sentence: str, *, has_verified_knowledge: bool) -> list[str]:
    """Return the names of rules this sentence breaks (empty = OK)."""
    negated = bool(_NEGATION.search(sentence))
    violations: list[str] = []
    for name, pattern in _ALWAYS.items():
        if pattern.search(sentence) and not (name == "action_claim" and negated):
            violations.append(name)
    if not has_verified_knowledge:
        for name, pattern in _UNVERIFIED_ONLY.items():
            if pattern.search(sentence) and not (name == "stock" and negated):
                violations.append(name)
    return violations


# --- policy -------------------------------------------------------------------


@dataclass
class PolicyOutcome:
    text: str
    triggered_rules: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def guardrail_triggered(self) -> bool:
        return bool(self.triggered_rules)


class ResponseShaper:
    """Feeds model output through cleanup, claim checks and length limits.

    Usage (streaming): call `feed(delta)` for each chunk and forward the
    sentences it returns; stop generating once `stopped` is True; call
    `finish()` at the end for the last sentence and the final outcome.
    For a complete reply, `shape(text)` does all of it at once.
    """

    def __init__(self, *, max_sentences: int, max_chars: int, has_verified_knowledge: bool) -> None:
        self.max_sentences = max_sentences
        self.max_chars = max_chars
        self.has_verified_knowledge = has_verified_knowledge
        self._buffer = ""
        self._emitted: list[str] = []
        self._chars = 0
        self.triggered_rules: list[str] = []
        self.truncated = False
        self.stopped = False

    def _accept(self, raw_sentence: str) -> list[str]:
        if self.stopped:
            return []
        sentence = to_plain_speech(raw_sentence)
        if not sentence:
            return []
        rules = check_sentence(sentence, has_verified_knowledge=self.has_verified_knowledge)
        if rules:
            self.triggered_rules = rules
            self.stopped = True
            return [VERIFICATION_RESPONSE]
        projected = self._chars + len(sentence) + (1 if self._emitted else 0)
        if len(self._emitted) >= self.max_sentences or (projected > self.max_chars and self._emitted):
            self.truncated = True
            self.stopped = True
            return []
        if projected > self.max_chars:  # a single over-long first sentence
            cut = sentence[: self.max_chars].rsplit(" ", 1)[0].rstrip(",;:- ")
            sentence = cut + "."
            self.truncated = True
            self.stopped = True
        self._emitted.append(sentence)
        self._chars = len(" ".join(self._emitted))
        return [sentence]

    def feed(self, delta: str) -> list[str]:
        if self.stopped:
            return []
        self._buffer += delta
        parts = _BOUNDARY.split(self._buffer)
        # The last part may be an unfinished sentence; keep it buffered.
        self._buffer = parts.pop() if parts else ""
        out: list[str] = []
        for part in parts:
            out.extend(self._accept(part))
        return out

    def finish(self) -> tuple[list[str], PolicyOutcome]:
        tail = self._accept(self._buffer) if self._buffer.strip() else []
        self._buffer = ""
        text = " ".join(self._emitted)
        if self.triggered_rules:
            text = f"{text} {VERIFICATION_RESPONSE}".strip()
        if not text:
            # The model produced nothing usable (e.g. only markdown or whitespace).
            text = VERIFICATION_RESPONSE
            tail = tail or [VERIFICATION_RESPONSE]
            self.triggered_rules = self.triggered_rules or ["empty_response"]
        return tail, PolicyOutcome(text=text, triggered_rules=self.triggered_rules, truncated=self.truncated)

    def shape(self, text: str) -> PolicyOutcome:
        self.feed(text + "\n")
        _, outcome = self.finish()
        return outcome
