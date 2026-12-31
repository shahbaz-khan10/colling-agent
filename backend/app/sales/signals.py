"""What a single message says, by clear phrasings only.

The text comes from speech recognition: no reliable punctuation, numbers as
digits or as words. A missed signal only means one less hint for the AI, which
reads the conversation itself; a wrong one would mislead it. So when in doubt,
these rules stay silent."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from app.ai.safety.guardrails import number_from_text
from app.sales.playbook import Objection


def _re(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def clean(text: str) -> str:
    return " ".join(text.replace("’", "'").split())


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean(text)) if s.strip()]


# --- objections ----------------------------------------------------------------------

_OBJECTIONS: dict[Objection, re.Pattern[str]] = {
    Objection.NOT_INTERESTED: _re(
        r"\b(?:not|no longer|never) (?:\w+ )?interested\b|\bnot for me\b|\bleave me alone\b"
        r"|\b(?:i|we) (?:don't|do not|won't|will not) (?:really )?(?:want|need|be buying|buy) "
        r"(?:it|this|that|any|anything|one|them|these|those)\b(?! (?:to|before|until|today|now))"
        r"|\bno interest in (?:this|that|it|buying)\b"
    ),
    Objection.WANTS_DISCOUNT: _re(
        r"\b(?:discount|coupon|promo code|better price|best price|lower (?:the )?price|price (?:down|match)|"
        r"reduce the price|(?:make|do) it (?:for )?(?:cheaper|less)|special (?:price|deal)|any (?:deals?|offers?))\b"
    ),
    Objection.TOO_EXPENSIVE: _re(
        r"\b(?:too|so|very|really|quite|pretty|bit) (?:expensive|pricey|costly|much money)\b"
        r"|\b(?:is|are|'s|'re|sounds|seems|looks|that|it) (?:expensive|pricey|overpriced)\b|\bthat's too much\b"
        r"|\b(?:can't|cannot|can not|couldn't) afford\b|\b(?:over|above|out of|beyond) my budget\b"
        r"|\bcosts? too much\b|\bmore than i (?:can|want to|wanted to) (?:spend|pay)\b|\btoo high\b"
        r"|\b(?:price|prices|cost|it|that)(?: is|'s| are| seems| looks)? (?:so|very|really|quite|way too) high\b"
    ),
    Objection.MUST_CONSULT: _re(
        r"\b(?:discuss|talk|speak|check|ask|consult)(?: (?:it|this|that))?(?: over)?(?: (?:with|to|about it with))? "
        r"(?:my|our) (?:\w+ )?(?:wife|husband|partner|spouse|boss|manager|team|family|parents?|mother|father|mom|dad|"
        r"brother|sister|son|daughter|friend|colleagues?|business partner)\b"
        r"|\bdiscuss (?:it |this |that )?with (?:someone|somebody|others|them|him|her)\b"
        r"|\b(?:talk|speak) (?:to|with) (?:someone|somebody) (?:else |about (?:it|this) )?(?:first|at home|at work)\b"
        r"|\bnot (?:only )?my decision\b"
    ),
    Objection.NEEDS_TIME: _re(
        r"\b(?:need|want|like|have|give me|take)(?: \w+){0,2} (?:time|day|days|while|minute)(?: \w+)? to (?:think|decide)\b"
        r"|\b(?:need|have|want|like|let me|going|i'll|i will) (?:to )?think (?:about|it|on|over)\b"
        r"|\bsleep on it\b|\bnot (?:ready|sure) (?:yet|to (?:buy|decide|order))\b|\bmaybe later\b|\bneed (?:some|more) time\b"
    ),
    Objection.USES_COMPETITOR: _re(
        r"\b(?:i|we)(?:'ve| have)? already (?:use|using|have|own|got|bought)\b(?! (?:it|this|that|told|a question))"
        r"|\b(?:i'm|we're|i am|we are) already (?:using|with|a customer)\b"
        r"|\bhappy with (?:my|our|the) (?:current|old|existing|other)\b"
    ),
    Objection.NO_TRUST: _re(
        r"\b(?:don't|do not|can't|cannot|hard to|not sure i) (?:really )?(?:trust|believe)\b"
        r"|\b(?:a|is this|this is|sounds like a) scam\b|\btoo good to be true\b|\bfake\b"
        r"|\bhow (?:do|can) i (?:know|trust|be sure)\b|\bnever heard of (?:you|this|your)\b"
    ),
}
# "Is there a discount?" and "it isn't expensive" must not be read the wrong way round.
_NOT_EXPENSIVE = _re(r"\b(?:not|isn't|aren't|wasn't) (?:that |too |so |very |really )*(?:expensive|pricey|much)\b")
_NOT_DISCOUNT = _re(r"\b(?:don't|do not) (?:need|want|care about) (?:a |any )?discount\b")


def objections(text: str) -> list[Objection]:
    text = clean(text)
    found = [o for o, pattern in _OBJECTIONS.items() if pattern.search(text)]
    if Objection.TOO_EXPENSIVE in found and _NOT_EXPENSIVE.search(text):
        found.remove(Objection.TOO_EXPENSIVE)
    if Objection.WANTS_DISCOUNT in found and _NOT_DISCOUNT.search(text):
        found.remove(Objection.WANTS_DISCOUNT)
    return found


_OTHER_INTEREST = _re(r"\b(?:but|however|instead|rather)\b")
_SHORT_NO = _re(r"^\W*(?:no|nope|nah)\b[\s,.!]*(?:thanks?|thank you)?\W*(?:(?:i'm|i am) (?:good|fine|ok|okay))?\W*(?:bye|goodbye)?\W*$")


def declines(text: str) -> bool:
    """The customer turns the whole offer down (not just one of the products)."""
    text = clean(text)
    m = _OBJECTIONS[Objection.NOT_INTERESTED].search(text)
    return m is not None and not _OTHER_INTEREST.search(text[m.end() :])


def short_no(text: str) -> bool:
    return bool(_SHORT_NO.match(clean(text)))


# --- interest and purchase -------------------------------------------------------------

_BUY = _re(
    r"\b(?:i'll|i will|we'll|we will|let me|i'd like to|i would like to|we'd like to|i want to|we want to|i'm going to|"
    r"i'm ready to|ready to|happy to) (?:\w+ )?(?:take|buy|order|purchase|get) (?!back|off|it back|in touch)"
    r"|\b(?:how|where) (?:do|can|could|would) (?:i|we) (?:\w+ )?(?:buy|order|purchase|pay|get (?:it|one|them))\b"
    r"|\b(?:can|could|may) (?:i|we) (?:buy|order|purchase|place an order|pay)\b"
    r"|\bplace (?:an|the|my) order\b|\bsign me up\b|\blet's (?:do it|go ahead|go for it)\b|\bi'll take (?:it|them|one|two)\b"
    r"|\b(?:i'd like|i would like|i want|we want|can i|could i|let me|i'll|i will|i'm ready to|ready to|happy to|"
    r"how (?:do|can) i) (?:to )?(?:\w+ )?(?:book|reserve|test[- ]drive)\b"
    r"|\b(?:i'd like|i would like|i want|we want|can i (?:get|have)|book me) an? (?:test[- ]drive|booking)\b"
)
_NOT_BUY = _re(
    r"\b(?:don't|do not|won't|will not|not going to|never|wouldn't|not ready to|not sure|before i|if i|thinking about|time to)\b"
    r"[^.?!]{0,30}\b(?:buy|order|purchase|take|get|pay|book|reserve|test[- ]drive)"
)
# "I want to get some information", "let me take a look".
_NOT_A_PURCHASE = _re(
    r"\b(?:take|get) (?:a |an |some |more |the )?(?:look|idea|information|info|details?|time|moment|minute|note|call|break|discount|advice|help)\b"
)
_POSITIVE = _re(
    r"\b(?:sounds?|looks?|that's|that is|it's) (?:\w+ )?(?:good|great|nice|perfect|interesting|excellent|amazing)\b"
    r"|\b(?:i|we) (?:really )?(?:like|love) (?:it|that|this|them|the)\b|\b(?:i'm|i am|we're|we are) (?:\w+ )?interested\b"
    r"|\btell me more\b|\bexactly what i\b"
)
_NOT_POSITIVE = _re(r"\b(?:not|don't|do not|isn't|doesn't|no)\b[^.?!]{0,15}\b(?:good|great|nice|perfect|interest\w*|like|love)")
_ASKS_DETAIL = _re(
    r"\b(?:price|cost|how much|stock|available|availability|deliver\w*|shipping|warranty|battery|feature\w*|spec\w*|"
    r"colou?rs?|size|weight|waterproof|compatible|difference|compare|recommend|suggest)\b"
)
_READY_DETAIL = _re(r"\b(?:price|cost|how much|stock|available|deliver\w*|shipping|pay(?:ment)?|warranty|return)\b")
_YES = _re(r"^\W*(?:yes|yeah|yep|sure|okay|ok|of course|definitely|please do|correct|right|absolutely|that one)\b")


def wants_to_buy(text: str) -> bool:
    text = clean(text)
    m = _BUY.search(text)
    return bool(m) and not _NOT_BUY.search(text) and not _NOT_A_PURCHASE.search(text)


def positive(text: str) -> bool:
    text = clean(text)
    return bool(_POSITIVE.search(text)) and not _NOT_POSITIVE.search(text)


def asks_detail(text: str) -> bool:
    return bool(_ASKS_DETAIL.search(text))


def asks_before_buying(text: str) -> bool:
    return bool(_READY_DETAIL.search(text))


def says_yes(text: str) -> bool:
    text = clean(text)
    return bool(_YES.match(text)) and len(text.split()) <= 12 and not objections(text)


_RECOMMEND = _re(
    r"\b(?:recommend|suggest|which (?:one|of|product)|what (?:do|would|can|should) (?:you|i)|best (?:one|option|for)|"
    r"good for|suitable|something (?:for|that|with|cheaper)|do you have|looking for|alternative\w*|any other|anything "
    r"(?:for|else|cheaper)|cheaper)\b"
)
_COMPARE = _re(r"\b(?:compare|comparison|difference|differences|versus|vs|better than|which (?:one )?(?:is|of (?:them|those|these|the two)))\b")
_CHEAPER = _re(r"\b(?:cheaper|less expensive|lower price|more affordable)\b")


def asks_recommendation(text: str) -> bool:
    return bool(_RECOMMEND.search(text))


def asks_comparison(text: str) -> bool:
    return bool(_COMPARE.search(text))


def asks_cheaper(text: str) -> bool:
    return bool(_CHEAPER.search(text))


# --- budget ----------------------------------------------------------------------------

_CURRENCIES = {
    "$": "USD", "dollar": "USD", "dollars": "USD", "usd": "USD", "bucks": "USD",
    "£": "GBP", "pound": "GBP", "pounds": "GBP", "gbp": "GBP", "€": "EUR", "euro": "EUR", "euros": "EUR", "eur": "EUR",
    "₹": "INR", "inr": "INR", "rs": "PKR", "rs.": "PKR", "pkr": "PKR",
}  # "rupees" alone can be Indian or Pakistani: left open
_NUM = (
    r"(?:\d[\d,]*(?:\.\d+)?\s?(?:k\b|thousand|hundred|lakh)?|"
    r"(?:(?:a|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
    r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|and)\b[\s-]*)+)"
)
_CUR = r"(?:[$£€₹]|\b(?:rs\.?|pkr|usd|gbp|eur|inr)(?=[\s\d]))"
_CUR_WORD = r"(?:dollars?|pounds?|euros?|rupees?|usd|gbp|eur|pkr|inr|bucks)"
_AMOUNT = rf"(?P<c1>{_CUR})?\s?(?P<n>{_NUM})\s?(?P<c2>{_CUR_WORD}\b)?"
_RANGE = _re(
    rf"\b(?:between|from)\s+(?:{_CUR})?\s?{_NUM}\s?(?:{_CUR_WORD})?\s*(?:and|to)\s+{_AMOUNT}"
)
_LIMIT = r"(?:under|below|less than|up to|at most|maximum(?: of)?|max|no more than|not more than|within|around|about|roughly|only have|only got)"
_BUDGET_CONTEXT = _re(r"\b(?:budget|spend|afford|pay (?:up to|about|around|at most|no more)|price range|go (?:up )?to|go as high as)\b")
_AFTER_BUDGET = _re(
    rf"\b(?:budget|spend|afford|pay|price range|go (?:up )?to|go as high as)\b(?:(?!\d)[^.?!]){{0,25}}?\s{_AMOUNT}"
)
_BEFORE_BUDGET = _re(rf"{_AMOUNT}\s+(?:is|was|as|would be)?\s*(?:my|our|the)?\s*(?:budget|maximum|max|limit)\b")
_LIMITED = _re(rf"\b{_LIMIT}\s+{_AMOUNT}")
_BARE = _re(_AMOUNT)
_NOT_MONEY = _re(
    r"^\s*(?:hours?|days?|weeks?|months?|years?|minutes?|people|persons?|of (?:them|these|those)|percent|%|inch\w*|cm|mm|kg|grams?|"
    r"km|miles|units?|pieces?|times?|watts?|gb|mah)\b"
)


@dataclass(frozen=True)
class Budget:
    amount: Decimal  # the most they want to spend
    currency: str | None  # None: not said


def _budget_from(m: re.Match[str], *, need_currency: bool = False) -> Budget | None:
    sign = (m.group("c1") or m.group("c2") or "").strip().lower()
    if need_currency and not sign:
        return None
    if not sign and _NOT_MONEY.match(m.string[m.end() :]):
        return None
    value = number_from_text(m.group("n"))
    if value is None or value <= 1:  # "a", "one": not an amount
        return None
    return Budget(value, _CURRENCIES.get(sign))


def budget(text: str, *, asked: bool = False) -> Budget | None:
    """`asked`: the AI's previous question was about the budget, so a bare number answers it."""
    text = clean(text)
    in_context = asked or bool(_BUDGET_CONTEXT.search(text))
    m = _RANGE.search(text)
    if m and (b := _budget_from(m, need_currency=not in_context)):
        return b
    for pattern in (_AFTER_BUDGET, _BEFORE_BUDGET):
        for m in pattern.finditer(text):
            if b := _budget_from(m):
                return b
    for m in _LIMITED.finditer(text):
        if b := _budget_from(m, need_currency=not in_context):
            return b
    if asked:
        for m in _BARE.finditer(text):
            if b := _budget_from(m):
                return b
    return None


# --- needs, problems, preferences --------------------------------------------------------

_NEED = _re(
    r"\b(?:i|we)(?:'m|'re| am| are)?(?: \w+)? (?:need|looking for|searching for|want|would like|require|shopping for|after)\b"
    r"|\b(?:i|we)'d like\b|\bsomething (?:for|that|with|to)\b|\bit (?:has to|must|should|needs to)\b"
    r"|\b(?:i|we) (?:mostly |mainly |often |usually |also |really )*(?:run|travel|fly|work|commute|play|train|exercise|swim|hike|cycle|study)\b"
    r"|\b(?:it's|they're|this is|it is) (?:a gift )?for (?:my|our|the|a)\b|\bimportant (?:to|for) me\b"
)
_PREFER = _re(r"\b(?:i|we)(?:'d| would)?(?: \w+)? prefer\b|\bmy favou?rite\b|\b(?:i|we) (?:don't|do not) (?:like|want) (?!it\b|this\b|that\b|any\b|to\b|them\b)")
_PAIN = _re(
    r"\b(?:problems?|issues?|trouble|annoy\w*|frustrat\w*|struggl\w*|tired of|sick of|uncomfortable|painful|hate)\b"
    r"|\b(?:keeps?|kept) (?:falling|breaking|dying|disconnecting|failing|losing|getting|running)\b|\bstopped working\b"
    r"|\b(?:it|they|mine|my \w+|battery)(?: \w+)? (?:broke|breaks?|hurts?|died|dies|falls? out|fell out)\b"
    r"|\bdoesn't (?:last|work|fit|hold|stay)\b|\bdon't (?:last|work|fit|hold|stay)\b|\btoo (?:heavy|slow|loud|noisy|small|big|bulky)\b"
)
# Wishes that are not product needs.
_NOT_NEED = _re(
    r"\b(?:discount|time|think|talk|speak|person|human|agent|buy|order|purchase|call(?:ing)? me|know|ask|cancel|stop|hear|"
    r"your (?:name|number|help)|information|details|discuss|check with)\b|\bno (?:problem|issues?|trouble)\b|\bnot interested\b"
)
_CHANGED = _re(r"\b(?:actually|changed my mind|instead|on second thoughts?|forget (?:that|about|it)|never mind|scratch that|no longer)\b")


@dataclass(frozen=True)
class Need:
    kind: str  # need | pain_point | preference
    quote: str  # the customer's own words


def needs(text: str, *, asked: bool = False) -> list[Need]:
    """`asked`: the AI's previous question was about their needs, so a plain answer is one."""
    out: list[Need] = []
    for sentence in sentences(text):
        quote = sentence[:200]
        if _PAIN.search(sentence) and not _NOT_NEED.search(sentence):
            out.append(Need("pain_point", quote))
        elif _PREFER.search(sentence) and not _NOT_NEED.search(sentence):
            out.append(Need("preference", quote))
        elif _NEED.search(sentence) and not _NOT_NEED.search(sentence) and not declines(sentence):
            out.append(Need("need", quote))
    if not out and asked:
        answer = clean(text)
        if (
            2 <= len(answer.split()) <= 30 and "?" not in answer and not objections(answer)
            and not short_no(answer) and not _NOT_NEED.search(answer) and not _UNSURE.search(answer)
        ):
            out.append(Need("need", answer[:200]))
    return out


_UNSURE = _re(r"\b(?:don't know|not sure|no idea|nothing)\b")


def changed_mind(text: str) -> bool:
    return bool(_CHANGED.search(clean(text)))


# --- timeline -----------------------------------------------------------------------------

_SOON = _re(
    r"\b(?:today|tonight|tomorrow|right away|right now|immediately|asap|as soon as possible|urgent(?:ly)?|this week|"
    r"by (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|the weekend)|in (?:a|two|three|a few|\d) days?)\b"
)
_WEEKS = _re(
    r"\b(?:next week|this month|in (?:a|one|two|three|a few|a couple of|\d) weeks?|within (?:a|the) month|end of the month|"
    r"before (?:christmas|eid|the holidays|my (?:trip|birthday|wedding)))\b"
)
_LATER = _re(
    r"\b(?:next (?:month|year)|in (?:a few|a couple of|two|three|six|\d+) months?|later this year|no (?:rush|hurry)|"
    r"not (?:right now|yet|in a hurry)|just (?:looking|browsing|curious)|some ?day)\b"
)
_TIMELINE_CONTEXT = _re(r"\b(?:need|want|buy|order|get|purchase|deliver\w*|have it|take|looking|arrive|start)\b")


def timeline(text: str, *, asked: bool = False) -> str | None:
    """soon | weeks | later"""
    text = clean(text)
    if _LATER.search(text):
        return "later"
    if not (asked or _TIMELINE_CONTEXT.search(text)):
        return None  # "how are you today?"
    if _WEEKS.search(text):
        return "weeks"
    return "soon" if _SOON.search(text) else None


# --- the AI's own questions ------------------------------------------------------------------

_TOPICS: dict[str, re.Pattern[str]] = {
    "budget": _re(r"\bbudget\b[^?]{0,20}\b(?:kitna|kya|kitni)\b|\b(?:kitna|kitne)\b[^?]{0,20}\b(?:kharch|budget)\b|\bkitne tak\b|\bwhat\b[^?]{0,25}\bbudget\b|\b(?:have|is there|got|share|tell me)\b[^?]{0,20}\bbudget\b|\bbudget (?:in mind|range)\b|\b(?:price range|(?:looking|want|like|plan\w*) to spend|how much (?:\w+ ){0,5}spend)\b"),
    "needs": _re(
        r"\bwhat (?:\w+ ){0,3}(?:will|do|would|are|is) (?:you|it|they)(?: \w+){0,2} (?:use|using|need|used|looking|want)\b"
        r"|\b(?:use|using|need) (?:it|them|this|these) for\b|\bwhat matters (?:most|the most)\b|\bmost important\b"
        r"|\bwhat (?:kind|type|sort) of (?:product|activit\w+|use)\b|\bwhat are you looking for\b"
        r"|\bkis (?:liye|kaam|cheez|maqsad|tarah)\b|\bkya (?:dhoond|chahiye|zaroorat)\w*|\bkaisi\b[^?]{0,15}\bchahiye\b"
        r"|\b(?:zyada|sab se) ahem\b|\bkaun\s?si (?:cheez|baat)\b"
    ),
    "timeline": _re(r"\bkab tak\b|\bkab (?:lena|chahiye|khareed|leni)\w*|\b(?:when (?:do|would|are|did) you (?:\w+ )?(?:need|want|plan\w*|like|hop\w*|look\w*)|how soon|by when)\b"),
    "confirm": _re(
        r"\b(?:would you like to|do you want to|shall (?:we|i)|ready to|want me to|interested in)\b[^?]{0,40}"
        r"\b(?:order|buy|go ahead|go with|purchase|take|proceed|book|booking|reserve|test[- ]drive|visit|come (?:in|by|to))\b"
        r"|\b(?:test\s*drive|visit|appointment|demo|book|order|showroom)\b[^?]{0,30}"
        r"\b(?:karna|lena|karwana|chahenge|pasand karenge|chahte|karenge|aayenge|aana)\b"
    ),
}


def question_topics(text: str) -> set[str]:
    """What the questions in an AI reply are about."""
    asked = [s for s in sentences(text) if s.endswith("?")]
    return {topic for topic, pattern in _TOPICS.items() if any(pattern.search(s) for s in asked)}


_ANYTHING_ELSE = _re(r"\banything else\b")


def offers_anything_else(text: str) -> bool:
    return bool(_ANYTHING_ELSE.search(text))


# --- words the AI must not use ----------------------------------------------------------------

_PRESSURE = _re(
    r"\b(?:act (?:now|fast|quickly)|don't miss|miss out|limited[- ]time|(?:only|just) (?:for )?today|today only|last chance|hurry|"
    r"before it's too late|you(?:'ll| will) regret|won't last|selling (?:out )?fast|running out fast|once in a lifetime|"
    r"you (?:must|have to|need to|should really) (?:buy|order|decide)|everyone (?:is|else is) buying|"
    r"(?:abhi|aaj hi) (?:faisla|order|book) (?:karein|kar lein|kijiye|kar lo)|mauqa (?:hath se|kho)\w*|sirf aaj|aakhri mauqa|"
    r"pachtayenge|pachtaoge|sab (?:log )?khareed rahe|"
    r"are you sure you (?:don't|do not) want|you'd be (?:crazy|foolish|silly)|why not just (?:buy|take|get) it)\b"
)


def pressures(sentence: str) -> bool:
    return bool(_PRESSURE.search(clean(sentence)))
