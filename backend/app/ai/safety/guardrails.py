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
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from app.ai.knowledge import KnowledgeSnippet
from app.ai.prompts import VERIFICATION_RESPONSE

# Said when nothing else of a reply could be used (it only put pressure on the customer).
LEFT_OUT_RESPONSE = "I understand, that's completely fine."
# The same two fixed answers for a customer who speaks Roman Urdu.
LEFT_OUT_RESPONSE_UR = "Main samajhta hoon, bilkul koi baat nahi."
VERIFICATION_RESPONSE_UR = (
    "Is baare mein abhi mere paas tasdeeq shuda maloomat nahi hai, is liye main andaza nahi lagaunga. "
    "Hamari team isay confirm karegi. Kya main aap ki kisi aur cheez mein madad kar sakta hoon?"
)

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
    r"isn't|aren't|wouldn't|couldn't|unsure|verify|verified|confirm whether|check whether"
    r"|nahi|nahin|bina|baghair|tasdeeq|confirm karna|check karna|maloom nahi)\b",
    re.I,
)

# Rules that apply only when no verified knowledge was supplied.
_UNVERIFIED_ONLY = {
    "price": re.compile(
        r"[$£€₹]\s?\d|\b\d[\d,]*(?:\.\d+)?\s?(?:dollars?|pounds?|euros?|rupees?|usd|gbp|eur|pkr|inr|bucks|cents?|pence)\b"
        r"|\b(?:costs?|priced at|price is)\s+(?:about\s+|around\s+|just\s+)?\d",
        re.I,
    ),
    "warranty": re.compile(r"\b\d+[- ](?:year|month|day)s?\s+(?:warranty|guarantee)\b", re.I),
    "stock": re.compile(
        r"\b(?:in stock|available (?:now|today|immediately)|ready to ship|ships? (?:today|tomorrow|within))\b",
        re.I,
    ),
}

_PERCENT_OFF = re.compile(r"\b(?:\d+(?:\.\d+)?\s?%|\d+(?:\.\d+)?\s?percent)\s+(?:off|discount)\b", re.I)
_DISCOUNT_PROMISE = re.compile(
    r"\b(?:i|we)(?:'ll| will| can| could)\s+(?:give|offer|get)\s+you\s+(?:a\s+|an\s+)?"
    r"(?:special\s+|exclusive\s+)?(?:discount|deal|special price|promo|coupon)"
    r"|\b(?:discount|riyayat)\s+(?:de\s+(?:denge|dunga|doonga|sakta|sakte|dete)|mil\s+(?:jayega|jayegi)|milega|milegi)\b",
    re.I,
)

# Rules that always apply (the agent can never do these, verified data or not).
_ALWAYS = {
    "action_claim": re.compile(
        r"\bi(?:'ve| have| just)\s+(?:just\s+)?(?:placed|processed|submitted|sent|emailed|texted|"
        r"scheduled|booked|confirmed|called|ordered|reserved|charged|refunded|cancel(?:l)?ed|"
        r"applied|added|updated)\b"
        r"|\b(?:your|the)\s+(?:order|purchase|booking|appointment)\s+(?:has been|is|was)\s+"
        r"(?:confirmed|placed|processed|booked|scheduled|complete|completed)\b"
        r"|\bi(?:'ll| will)\s+(?:go ahead and\s+)?(?:send|email|text|call|book|schedule|place|"
        r"process|confirm|reserve|charge|refund)\b"
        r"|\b(?:we|our team|they)(?:'ve| have)\s+(?:just\s+)?(?:placed|processed|received|confirmed|shipped|booked)\s+your\b"
        r"|\byour\s+(?:order|purchase|payment)\s+(?:is|will be)\s+(?:now\s+)?(?:on its way|on the way|being processed|shipped|in)\b"
        r"|\byour\s+order\s+(?:number|id)\s+is\b|\bthank you for your (?:order|purchase)\b"
        # Roman Urdu: "maine order kar diya", "main abhi book kar deta hoon", "order place ho gaya".
        r"|\b(?:maine|main\s+ne|humne|hum\s+ne)\b[^.?!]{0,25}\b(?:order|book|confirm|schedule|reserve|bhej|send|email|"
        r"message|refund|cancel|call)\w*\s+(?:kar\s+(?:di|diya|dia|diye)|de\s+(?:di|diya)|bhej\s+(?:di|diya))\b"
        r"|\b(?:main|hum)\b[^.?!]{0,40}?\b(?:book|order|confirm|schedule|reserve)\s+kar\s+(?:deta|deti|dete|dunga|doonga|denge|raha|rahi|rahe)\b"
        r"|\b(?:order|purchase|payment)\s+(?:place|confirm|process|book)\s+ho\s+(?:gaya|gayi|chuka|chuki)\b",
        re.I,
    ),
}

# --- checking values against catalogue facts ----------------------------------

_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_CURRENCY_WORD = r"(?:dollars?|pounds?|euros?|rupees?|usd|gbp|eur|pkr|inr|bucks)"
_MONEY_PREFIX = re.compile(rf"(?:[$£€₹]|\b(?:rs\.?|pkr|usd|gbp|eur|inr)\s?)\s?({_NUMBER})", re.I)
_MONEY_SUFFIX = re.compile(rf"\b({_NUMBER})\s?{_CURRENCY_WORD}\b(?:\s+and\s+(\d{{1,2}})\s+cents?)?", re.I)
_MONEY_VERB = re.compile(
    rf"\b(?:costs?|priced at|price is|sells? for|goes for)\s+(?:about\s+|around\s+|just\s+|only\s+)?({_NUMBER})\b",
    re.I,
)
_UNITS = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "lac": 100_000, "million": 1_000_000, "crore": 10_000_000}
# Longest first, so "ninety" is not read as "nine" + "ty".
_NUM_WORD = "|".join(sorted([*_UNITS, *_TENS, *_SCALES], key=len, reverse=True))
_WORDS = rf"(?:(?:{_NUM_WORD})\b(?:[\s-]+(?:and\s+)?(?:{_NUM_WORD})\b)*)"
_MONEY_WORDS = re.compile(
    rf"\b({_WORDS})\s+{_CURRENCY_WORD}\b(?:\s+(?:and\s+)?({_WORDS})(?:\s+cents?)?)?", re.I
)
_MONEY_PREFIX_WORDS = re.compile(
    rf"(?:[$£€₹]|\b(?:rs\.?|pkr|usd|gbp|eur|inr)\s?)\s?({_WORDS})|\b(?:costs?|priced at|price is|sells? for)\s+({_WORDS})",
    re.I,
)
_PERCENT = re.compile(rf"\b({_NUMBER}|{_WORDS})\s?(?:%|percent)", re.I)
_DISCOUNT_WORDS = re.compile(r"\b(?:off|discount\w*|sale|save|saving|offer|deal|promo\w*|coupon)\b", re.I)
_OFFER_CLAIM = re.compile(r"\b(?:discount\w*|on sale|promotion|promo|coupon|special offer|% off|percent off)\b", re.I)
_WARRANTY = re.compile(r"\b(\d+)[- ](year|month|day)s?\s+(?:warranty|guarantee)\b", re.I)


def _words_to_number(text: str) -> Decimal | None:
    total, current = 0, 0
    seen = False
    for word in re.split(r"[\s-]+", text.lower()):
        if word in ("", "and"):
            continue
        if word in _UNITS:
            current += _UNITS[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word == "hundred":
            current = max(current, 1) * 100
        elif word in _SCALES:
            total += max(current, 1) * _SCALES[word]
            current = 0
        else:
            return None
        seen = True
    return Decimal(total + current) if seen else None


def _to_decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except Exception:
        return None


_SHORT_SCALES = {"k": 1000, "thousand": 1000, "hundred": 100, "lakh": 100_000}


def number_from_text(text: str) -> Decimal | None:
    """One number in digits or words: "5,000", "5k", "two hundred fifty", "a hundred"."""
    text = text.strip().lower().rstrip("-")
    if m := re.fullmatch(rf"({_NUMBER})\s?(k|thousand|hundred|lakh)?", text):
        value = _to_decimal(m.group(1))
        return value * _SHORT_SCALES[m.group(2)] if value is not None and m.group(2) else value
    if m := re.fullmatch(r"(.*?)[\s-]*lakh", text):
        value = number_from_text(m.group(1) or "one")
        return value * 100_000 if value is not None else None
    return _words_to_number(re.sub(r"\b(?:a|and)\b", " ", text))


_DIGIT_SCALES = {"crore": 10_000_000, "million": 1_000_000, "lakh": 100_000, "lac": 100_000, "thousand": 1000, "hundred": 100}
_SCALED = re.compile(
    # "38 lakh, 90 thousand": a comma may part the two, but then the second needs its own scale.
    rf"\b({_NUMBER})\s?(crore|million|lakh|lac|thousand)\b"
    rf"(?:\s+(?:and\s+)?({_NUMBER})\s?(lakh|lac|thousand|hundred)?\b|,\s+(?:and\s+)?({_NUMBER})\s?(lakh|lac|thousand|hundred)\b)?",
    re.I,
)


def _expand_scales(sentence: str) -> str:
    """"Rs 54 lakh 99 thousand" -> "Rs 5499000", so the amount can be checked like any other."""

    def full(m: re.Match[str]) -> str:
        first, scale = _to_decimal(m.group(1)), _DIGIT_SCALES[m.group(2).lower()]
        if first is None:
            return m.group(0)
        value = first * scale
        rest = m.group(3) or m.group(5)
        rest_scale = _DIGIT_SCALES.get((m.group(4) or m.group(6) or "").lower(), 1)
        if rest is not None:
            if rest_scale >= scale or (v := _to_decimal(rest)) is None:
                return m.group(0)
            value += v * rest_scale
        return str(int(value)) if value == value.to_integral_value() else str(value)

    return _SCALED.sub(full, sentence)


def money_amounts(sentence: str) -> list[Decimal]:
    """Every money amount stated in a sentence, in digits or in words."""
    found: list[Decimal] = []
    sentence = _expand_scales(sentence)
    for m in _MONEY_PREFIX.finditer(sentence):
        if (v := _to_decimal(m.group(1))) is not None:
            found.append(v)
    for m in _MONEY_SUFFIX.finditer(sentence):
        if (v := _to_decimal(m.group(1))) is not None:
            if m.group(2):
                v += Decimal(m.group(2)) / 100
            found.append(v)
    for m in _MONEY_VERB.finditer(sentence):
        if (v := _to_decimal(m.group(1))) is not None:
            found.append(v)
    for m in _MONEY_PREFIX_WORDS.finditer(sentence):  # "Rs three lakh eighty-nine thousand"
        v = _words_to_number(m.group(1) or m.group(2))
        # After "costs" only a real amount counts: "priced at one of the lowest levels" is not a price.
        if v is not None and (m.group(1) or v >= 100):
            found.append(v)
    for m in _MONEY_WORDS.finditer(sentence):
        whole = _words_to_number(m.group(1))
        if whole is None:
            continue
        if m.group(2) and (cents := _words_to_number(m.group(2))) is not None and cents < 100:
            whole += cents / 100
        found.append(whole)
    return found


def _percents(sentence: str) -> list[Decimal]:
    out: list[Decimal] = []
    for m in _PERCENT.finditer(sentence):
        raw = m.group(1)
        value = _to_decimal(raw) if raw[0].isdigit() else _words_to_number(raw)
        if value is not None:
            out.append(value)
    return out


@dataclass(frozen=True)
class VerifiedFacts:
    """What the catalogue allows the reply to state (see app/knowledge/facts.py)."""

    prices: frozenset[Decimal] = frozenset()
    discounts: frozenset[Decimal] = frozenset()
    in_stock: bool = False
    text: str = ""
    # What the customer said they can spend. It may be repeated as their budget, never as a price.
    budget: Decimal | None = None

    @classmethod
    def from_snippets(cls, snippets: list[KnowledgeSnippet]) -> VerifiedFacts:
        prices: set[Decimal] = set()
        discounts: set[Decimal] = set()
        for s in snippets:
            prices.update(s.prices)
            discounts.update(s.discounts)
        return cls(
            prices=frozenset(prices),
            discounts=frozenset(discounts),
            in_stock=any(s.in_stock for s in snippets),
            text=" ".join(s.text for s in snippets if s.kind == "fact").lower(),
        )

    def price_allowed(self, amount: Decimal, *, about_budget: bool = False) -> bool:
        return amount in self.prices or any(abs(amount - p) < Decimal("0.005") for p in self.prices) or (
            about_budget and amount == self.budget
        )

    def discount_allowed(self, percent: Decimal) -> bool:
        return any(abs(percent - d) < Decimal("0.005") for d in self.discounts)


_BUDGET_WORDS = re.compile(r"\b(?:budget|spend|afford|price range)\b", re.I)


def _check_against_facts(sentence: str, negated: bool, facts: VerifiedFacts) -> list[str]:
    violations: list[str] = []
    about_budget = bool(_BUDGET_WORDS.search(sentence))
    if any(not facts.price_allowed(a, about_budget=about_budget) for a in money_amounts(sentence)):
        violations.append("price")
    if _DISCOUNT_WORDS.search(sentence):
        if any(not facts.discount_allowed(p) for p in _percents(sentence)):
            violations.append("discount")
        elif not facts.discounts and not negated and _OFFER_CLAIM.search(sentence):
            violations.append("discount")
    for m in _WARRANTY.finditer(sentence):
        if not re.search(rf"\b{m.group(1)}[- ]{m.group(2).lower()}s?\b", facts.text):
            violations.append("warranty")
            break
    if not facts.in_stock and not negated and _UNVERIFIED_ONLY["stock"].search(sentence):
        violations.append("stock")
    return violations


def check_sentence(
    sentence: str, *, has_verified_knowledge: bool, facts: VerifiedFacts | None = None
) -> list[str]:
    """Return the names of rules this sentence breaks (empty = OK).

    With `facts` (catalogue knowledge), every price, discount, warranty and
    stock claim must match a verified value. Without it, `has_verified_knowledge`
    keeps the Phase 2 behaviour: such claims are blocked unless knowledge exists.
    """
    negated = bool(_NEGATION.search(sentence))
    violations: list[str] = []
    for name, pattern in _ALWAYS.items():
        if pattern.search(sentence) and not (name == "action_claim" and negated):
            violations.append(name)
    if _DISCOUNT_PROMISE.search(sentence):
        violations.append("discount")
    if facts is not None:
        violations += [v for v in _check_against_facts(sentence, negated, facts) if v not in violations]
        return violations
    if _PERCENT_OFF.search(sentence) and "discount" not in violations:
        violations.append("discount")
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

    # Why sentences were left out (repeated question, pressure).
    left_out: list[str] = field(default_factory=list)
    # The sentence a claim check stopped, so the log shows what was wrong with it.
    blocked: str | None = None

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

    def __init__(
        self,
        *,
        max_sentences: int,
        max_chars: int,
        has_verified_knowledge: bool,
        facts: VerifiedFacts | None = None,
        unwanted: Callable[[str], str | None] | None = None,
        instead: Callable[[str, str], str | None] | None = None,
        roman_urdu: bool = False,
    ) -> None:
        """`unwanted` names the reason to leave a sentence out (e.g. a question that was
        already answered). A reply never becomes empty because of it. `instead` may
        give a true sentence to say in its place."""
        self.instead = instead
        self.unwanted = unwanted
        self._verification = VERIFICATION_RESPONSE_UR if roman_urdu else VERIFICATION_RESPONSE
        self._left_out_response = LEFT_OUT_RESPONSE_UR if roman_urdu else LEFT_OUT_RESPONSE
        self.left_out: list[str] = []
        self._spare: str | None = None
        self.max_sentences = max_sentences
        self.max_chars = max_chars
        self.has_verified_knowledge = has_verified_knowledge
        self.facts = facts
        self._buffer = ""
        self._emitted: list[str] = []
        self._chars = 0
        self.triggered_rules: list[str] = []
        self.blocked: str | None = None
        self.truncated = False
        self.stopped = False

    def _accept(self, raw_sentence: str) -> list[str]:
        if self.stopped:
            return []
        sentence = to_plain_speech(raw_sentence)
        if not sentence:
            return []
        rules = check_sentence(
            sentence, has_verified_knowledge=self.has_verified_knowledge, facts=self.facts
        )
        if rules:
            self.triggered_rules = rules
            self.blocked = sentence[:300]
            self.stopped = True
            return [self._verification]
        if self.unwanted is not None and (why := self.unwanted(sentence)):
            self.left_out.append(why)
            if why not in ("pressure", "unsupported_feature", "unbacked_promise", "selling_when_upset"):
                self._spare = self._spare or sentence
            replacement = self.instead(sentence, why) if self.instead else None
            if replacement is None or replacement in self._emitted:
                return []
            sentence = replacement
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
        if not self._emitted and not self.triggered_rules and self._spare:
            self._emitted.append(self._spare)
            tail = [self._spare]
        text = " ".join(self._emitted)
        if self.triggered_rules:
            text = f"{text} {self._verification}".strip()
        if not text and self.left_out and "unsupported_feature" not in self.left_out:
            text = self._left_out_response
            tail = [text]
        if not text:
            # The model produced nothing usable (e.g. only markdown or whitespace).
            text = self._verification
            tail = tail or [self._verification]
            self.triggered_rules = self.triggered_rules or ["empty_response"]
        return tail, PolicyOutcome(
            text=text, triggered_rules=self.triggered_rules, truncated=self.truncated, left_out=self.left_out,
            blocked=self.blocked,
        )

    def shape(self, text: str) -> PolicyOutcome:
        self.feed(text + "\n")
        _, outcome = self.finish()
        return outcome
