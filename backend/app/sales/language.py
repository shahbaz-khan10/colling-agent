"""Which language the customer speaks (English, Roman Urdu or Urdu script), and what their
Roman Urdu words mean in the plain English phrasings the rest of the sales rules already read.

Roman Urdu has no fixed spelling ("mujhe", "mujhy", "mjhe"), so words are first brought to
one spelling. Then fixed phrase rules turn clear phrasings into English: "mujhe call mat
karo" -> "don't call me.", "30 lakh ka budget hai" -> "my budget is Rs 3000000.". Nothing
is guessed: words no rule knows add nothing, and the customer's own words are always kept
(for the model, the transcript and the CRM). Safety rules (stop calling, a person) read
the English hints exactly like English speech."""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence
from decimal import Decimal


class Language(str, enum.Enum):
    ENGLISH = "en"
    ROMAN_URDU = "roman_ur"
    URDU = "ur"  # Urdu script


_URDU_SCRIPT = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")

# One spelling for each word. Only words that are not also English words.
_SPELLINGS: dict[str, tuple[str, ...]] = {
    "mujhe": ("mujhy", "mujhay", "mjhe", "mjhy", "mujhai", "muje", "mujhko", "mujh"),
    "chahiye": ("chahye", "chahiay", "chahie", "chaiye", "chaheye", "chahiyay", "chahiey", "chiye", "chaye", "chahiya"),
    "nahi": ("nai", "nhi", "nahin", "nahee", "nahe", "nhn", "nahi", "ni"),
    "aap": ("ap", "aap"),
    "aapka": ("apka", "apki", "aapki", "apke", "aapke"),
    "aapko": ("apko", "apku"),
    "kya": ("kia", "kyaa"),
    "hai": ("hy", "hae", "haai"),
    "hain": ("hn", "hen", "hein"),
    "hoon": ("hun", "hu", "hoo", "hon"),
    "karo": ("kro", "kro", "kardo", "krdo"),
    "karna": ("krna", "karnaa"),
    "karein": ("karen", "kren", "krein", "kijiye", "kijiyega", "kijie"),
    "bohat": ("bohot", "bahut", "bht", "boht", "buhat", "bohut", "bhot"),
    "zyada": ("ziada", "zyda", "ziyada", "zayada", "zada", "jyada", "ziyadah"),
    "paise": ("paisay", "pesay", "paisy", "pese", "paisa", "pesa", "paise"),
    "theek": ("thik", "thk", "theak", "teek", "tik", "thek", "thiik"),
    "haan": ("han", "haa", "haanji", "hanji"),
    "shukriya": ("shukria", "shukriyah", "shukarya", "shukrya"),
    "mehnga": ("mehenga", "mahanga", "mehngi", "mehangi", "mehnge", "mehenge", "mehanga", "mahangi", "mehnga"),
    "sasta": ("sasti", "saste", "sastaa"),
    "qist": ("qisto", "qiston", "kisht", "kishton", "qisten", "aqsaat", "qistein", "installments", "installment"),
    "lakh": ("lac", "laakh", "lakhs", "lacs"),
    "crore": ("karor", "carore", "crores", "karore"),
    "hazar": ("hazaar", "hzar", "hazaar", "hajar"),
    "gaari": ("gari", "gadi", "gaadi", "garri"),
    "batao": ("btao", "bataiye", "bataein", "batain", "batayein", "bataen", "bata", "bataye"),
    "abhi": ("abi", "abhie"),
    "acha": ("achha", "achaa", "accha", "acchha"),
    "achi": ("achhi", "acchi"),
    "zaroor": ("zarur", "zaroorr", "zror"),
    "zaroorat": ("zarurat", "zaroorat", "zrurat"),
    "bilkul": ("bilkol", "blkul"),
    "masroof": ("masruf", "masroof"),
    "chahta": ("chahte", "chahti", "chahtay"),
    "qeemat": ("qimat", "keemat", "kimat", "qeemath"),
    "samajh": ("samjh", "smjh", "samaj", "samjha", "samjhi"),
    "soch": ("sooch",),
    "mat": ("mt",),
    "baje": ("bajay", "bje", "baja"),
    "parson": ("parso", "parsoon"),
    "shaam": ("sham",),
    "subah": ("subha", "sobah", "suba"),
    "dopehar": ("dopahar", "dupehar", "dopehr"),
    "insaan": ("insan", "insaan"),
    "banda": ("banday", "bande", "bandy"),
    "dobara": ("dubara", "dobarah"),
    "lena": ("laina", "lenaa"),
    "khareedna": ("kharidna", "khareedna", "khareedne", "kharidne"),
    "pasand": ("psand",),
    "tafseel": ("tafsil", "tafseelat"),
    "mazeed": ("mazid",),
    "kitne": ("kitny", "kitnay"),
    "kitna": ("kitnaa",),
    "waqt": ("wakt", "waqat"),
    "baat": ("bat",),
    # English words as Hindi script writes them ("कॉल" -> "kol").
    "call": ("kol", "kaul"),
    "phone": ("fon", "phon"),
}
_ONE_SPELLING = {variant: word for word, variants in _SPELLINGS.items() for variant in variants}

# Words that mark Roman Urdu. Left out: words that are also common English words ("me", "to",
# "he", "main", "par", "bat"), so English is never taken for Roman Urdu.
_MARKERS = frozenset(
    """mujhe chahiye nahi aap aapka aapko kya hai hain hoon karo karna karein bohat zyada paise theek haan shukriya
    mehnga sasta qist lakh crore hazar gaari batao abhi acha achi zaroor zaroorat bilkul masroof chahta qeemat samajh
    mera meri mere hamara hamari humein hamein yeh woh kitna kitne kab kahan kyun kaise kaun konsi lekin magar
    sakta sakti sakte raha rahi rahe tha thi thay ji jee baad mein ka ki ke ko se ho hum tum ap aur bhi koi kuch
    lena leni dena kal parson soch baje subah shaam dopehar raat aaj insaan banda dobara khareedna pasand tafseel
    mazeed waqt baat bataen karunga karungi karenge chalo achaa wala wali walay liye sirf bas phir pehle zara thora
    thori agar toh ab itna itni na mat aainda hata nikal karwao karwa dein lein jaldi gaya gayi wala""".split()
)
_ENGLISH_ONLY = frozenset(
    """i you we the is are am was were it this that what which how much do does have has want need looking please
    and but or for with about price cost can could would will my your our not no yes okay sure thanks thank call""".split()
)


def normalize(text: str) -> str:
    """Lower case, one spelling per Roman Urdu word, plain spaces."""
    text = text.replace("’", "'").lower()
    words = re.findall(r"\d+(?:[.,]\d+)?|[a-z0-9']+|[^\sa-z0-9']", text)
    out = [_ONE_SPELLING.get(w, w) for w in words]
    joined = " ".join(out)
    joined = re.sub(r"\s+([.,!?;:])", r"\1", joined)
    return re.sub(r"\bbad (?=mein\b|me\b|mai\b)", "baad ", joined)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", normalize(text))


def detect(text: str) -> Language | None:
    """The language of one message, or None when it could be either (a name, a number, "ok")."""
    if _URDU_SCRIPT.search(text):
        return Language.URDU
    words = _words(text)
    if not words:
        return None
    marks = sum(w in _MARKERS for w in words)
    english = sum(w in _ENGLISH_ONLY for w in words)
    if marks >= 2 and marks >= english:
        return Language.ROMAN_URDU
    if marks == 1 and len(words) <= 3 and english == 0:
        return Language.ROMAN_URDU  # "ji", "nahi shukriya", "theek hai"
    if english >= 1 and marks == 0 and len(words) >= 3:
        return Language.ENGLISH
    if english >= 2 and english > marks * 2:
        return Language.ENGLISH
    return None


def conversation_language(customer_messages: Sequence[str], start: Language = Language.ENGLISH) -> Language:
    """The language to answer in: the customer's, without jumping at one mixed word.

    One clear Roman Urdu (or Urdu) message is enough to switch to it; going back to English
    takes two clear English messages in a row, because Pakistani customers mix in English
    words ("around 150 thousand") without meaning to switch."""
    current, english_run = start, 0
    for message in customer_messages:
        said = detect(message)
        if said in (Language.ROMAN_URDU, Language.URDU):
            current, english_run = said, 0
        elif said is Language.ENGLISH:
            english_run += 1
            if current is Language.ENGLISH or english_run >= 2:
                current = Language.ENGLISH
        # None: a name, a number, "ok": the language stays as it is
    return current


# --- amounts: "30 lakh", "1.5 crore", "150 hazar", "tees lakh" ------------------------------

_URDU_NUMBERS = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "pandrah": 15, "bees": 20, "pachees": 25,
    "tees": 30, "paintees": 35, "chalees": 40, "chaalees": 40, "paintalees": 45, "pachaas": 50, "pachas": 50,
    "saath": 60, "sattar": 70, "pachattar": 75, "assi": 80, "nawway": 90, "sau": 100,
    "dedh": Decimal("1.5"), "derh": Decimal("1.5"), "dhai": Decimal("2.5"), "dhaai": Decimal("2.5"),
}
_SCALE = {"lakh": 100_000, "crore": 10_000_000, "hazar": 1000, "thousand": 1000, "k": 1000, "million": 1_000_000}
_NUMBER_WORD = "|".join(sorted(_URDU_NUMBERS, key=len, reverse=True))
_QTY = rf"(?:\d+(?:[.,]\d+)?|{_NUMBER_WORD})"
_AMOUNT_RE = re.compile(
    rf"\b(?:(?P<low>{_QTY})\s*(?:se|to|-|ya)\s*)?(?P<n>{_QTY})\s*(?P<s>lakh|crore|hazar|thousand|million|k)\b"
    rf"(?:\s+(?P<n2>{_QTY})\s*(?P<s2>hazar|thousand))?"
)
_BUDGET_WORDS = re.compile(
    r"\b(?:budget|tak|ke andar|range|se zyada nahi|se upar nahi|afford|kharch|paas|mere paas|hamare paas|limit)\b"
)


def _quantity(q: str) -> Decimal | None:
    if q in _URDU_NUMBERS:
        return Decimal(_URDU_NUMBERS[q])
    try:
        return Decimal(q.replace(",", "."))
    except ArithmeticError:
        return None


def amounts(text: str) -> list[int]:
    """Every amount said with a scale, in rupees: "25 se 30 lakh" -> [3000000] (the most)."""
    found: list[int] = []
    for m in _AMOUNT_RE.finditer(normalize(text)):
        n = _quantity(m.group("n"))
        if n is None:
            continue
        value = n * _SCALE[m.group("s")]
        if m.group("n2") and (n2 := _quantity(m.group("n2"))) is not None:
            value += n2 * _SCALE[m.group("s2")]
        found.append(int(value))
    return found


# --- days and times --------------------------------------------------------------------------

_DAYS = {
    "aaj": "today", "kal": "tomorrow", "parson": "the day after tomorrow",
    "peer": "monday", "somwar": "monday", "mangal": "tuesday", "budh": "wednesday", "jumeraat": "thursday",
    "jumerat": "thursday", "juma": "friday", "jumma": "friday", "hafta": "saturday", "haftay": "saturday",
    "sanichar": "saturday", "itwaar": "sunday", "itwar": "sunday", "itvaar": "sunday",
}
_PERIOD = {"subah": "am", "dopehar": "pm", "shaam": "pm", "raat": "pm"}
_PERIOD_WORD = {"subah": "morning", "dopehar": "afternoon", "shaam": "evening", "raat": "night"}
_CLOCK = re.compile(
    r"\b(?:(?P<half>sadhe|saadhe|sarhe)\s+|(?P<quarter>sawa)\s+|(?P<less>paune|pone)\s+)?"
    r"(?P<h>\d{1,2}|dedh|derh|dhai|dhaai|ek|do|teen|char|chaar|paanch|panch|chhe|saat|aath|nau|das|gyarah|barah)"
    r"(?:[:.](?P<m>\d{2}))?\s*baje\b"
)


def _when(n: str) -> list[str]:
    hints: list[str] = []
    for word, day in _DAYS.items():
        if re.search(rf"\b{word}\b", n):
            # "kal" also means yesterday: only a day when it is about meeting or calling.
            if word == "kal" and re.search(r"\b(?:tha|thi|the|gaya|gayi|kiya|aaye|aaya)\b", n):
                continue
            hints.append(day)
            break
    period = next((p for p in _PERIOD if re.search(rf"\b{p}\b", n)), None)
    m = _CLOCK.search(n)
    if m:
        h = m.group("h")
        if h in ("dedh", "derh"):
            hour, minute = 1, 30
        elif h in ("dhai", "dhaai"):
            hour, minute = 2, 30
        else:
            hour = int(h) if h.isdigit() else int(_URDU_NUMBERS[h])
            minute = int(m.group("m") or 0)
            if m.group("half"):
                minute = 30
            elif m.group("quarter"):
                minute = 15
            elif m.group("less"):
                hour, minute = hour - 1 or 12, 45
        if 1 <= hour <= 12 and minute < 60:
            if period:
                hints.append(f"at {hour}:{minute:02d} {_PERIOD[period]}")
            elif minute:
                # Business hours, as for "at 3" in English: up to 7 is the afternoon.
                hints.append(f"at {hour + 12 if hour <= 7 else hour}:{minute:02d}")
            else:
                hints.append(f"at {hour}")
    elif period:
        hints.append(f"in the {_PERIOD_WORD[period]}")
    return hints


# --- phrase rules ------------------------------------------------------------------------------


def _r(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


_NEGATION = _r(r"\b(?:nahi|mat|na)\b")
_BUT = _r(r"\b(?:lekin|magar|balki|bajaye|but)\b")

_STOP = _r(
    r"\b(?:call|phone|fon|rabta)\s+(?:bilkul\s+)?(?:mat|na|nahi)\s+(?:karo|karna|karein|kiya karo|kiya karein|karte|karen)\b"
    r"|\b(?:mera|hamara|is)?\s*number\b[^.?!]{0,25}\b(?:hata|nikal|delete|remove|khatam|kaat)\w*"
    r"|\b(?:list|record)\s+se\s+(?:nikal|hata|delete|remove)\w*"
)
_STOP_FOR_NOW = _r(r"\b(?:abhi|is waqt|aaj|filhal)\b")
_STOP_FOR_GOOD = _r(r"\b(?:dobara|aainda|kabhi|phir se|phir kabhi|kabhi bhi|is number)\b")
_PERSON = (
    r"(?:insaan|banda|aadmi|admi|person|representative|manager|agent|staff|operator|supervisor|team|officer|"
    r"salesman|sales\s*team|ladke|larke)"
)
_HUMAN = _r(
    rf"\b{_PERSON}\b[^.?!]{{0,15}}?\b(?:se|ko)\b[^.?!]{{0,15}}?"
    r"\b(?:baat|connect|transfer|mila|milao|milwa\w*|phone|call|de)\b[^.?!]{0,12}?"
    r"\b(?:karao|karwao|karwa|kara|karni|karna|karwayein|karwaein|do|dein|dijiye|chahta|chahiye|milao)\b"
)
_YES = _r(
    r"^\W*(?:ji\s+haan|haan\s+ji|ji|haan|bilkul|zaroor|theek\s+hai|theek|acha|sahi\s+hai|sahi|g|jee|ha|okay|ok|chalo)\b"
)
# "Bataiye", "ji boliye": go ahead (an answer to "is this a good time?").
_GO_AHEAD = _r(r"^\W*(?:(?:ji|haan|jee)\W+){0,3}(?:batao|boliye|bolo|farmaiye|kahiye|sunaiye)(?:\W+ji)?\W*$")
_SHORT_NO = _r(r"^\W*(?:ji\s+)?nahi(?:\s+ji)?(?:\s+(?:shukriya|bas|bhai|sir|madam))*\W*$")
_NOT_INTERESTED = _r(
    r"\b(?:interest|interested|dilchaspi|shauq)\b[^.?!]{0,10}\bnahi\b"
    r"|\bnahi\s+(?:chahiye|lena|leni|lenge|khareedna|chahta|zaroorat)\b"
    r"|\b(?:zaroorat|chahiye|lena|leni|khareedna)\s+nahi\b"
    r"|\btang\s+(?:mat|na)\s+karo\b|\bpareshan\s+(?:mat|na)\s+karo\b"
)
_EXPENSIVE = _r(
    r"\bmehnga\b|\b(?:price|qeemat|rate|daam)\b[^.?!]{0,15}\bzyada\b|\bbohat\s+zyada\s+(?:hai|hain|price|qeemat|paise)\b"
    r"|\bafford\s+nahi\b|\bbudget\s+se\s+(?:bahar|zyada|upar|ooper)\b|\bpaise\s+nahi\b|\bitne\s+paise\b"
)
_DISCOUNT = _r(
    r"\bdiscount\b|\briyayat\b|\bkam\s+(?:karo|kar\s+do|kar\s+dein|kar\s+sakte|ho\s+sakti|ho\s+sakta|hogi|hoga|karein)\b"
    r"|\b(?:aakhri|last|final|best)\s+(?:price|rate|qeemat)\b|\bkuch\s+kam\b|\bkoi\s+offer\b"
)
_NEEDS_TIME = _r(
    r"\bsoch\w*\b|\b(?:time|waqt)\s+(?:chahiye|do|dein|de\s+do)\b|\bfaisla\b[^.?!]{0,10}\b(?:baad|nahi|karna)\b"
)
_LATER_MYSELF = _r(r"\b(?:main|hum)\s+(?:khud\s+)?(?:baad\s+mein|phir|kal)\s+(?:call|phone|rabta)\s+(?:karunga|karungi|karenge|kar\s+lunga)\b")
_CONSULT = _r(
    r"\b(?:ghar\s+walon|gharwalon|ghar\s+wale|biwi|begum|wife|husband|shohar|miyan|abbu|ammi|walid|walida|family|"
    r"partner|bhai|behen|boss|beta|beti|dost|walidain)\b[^.?!]{0,12}\b(?:se|ko)\b[^.?!]{0,12}"
    r"\b(?:pooch|mashwara|mashwarah|baat|discuss|bata|dikha)\w*"
)
_BUSY = _r(
    r"\b(?:busy|masroof)\b|\b(?:abhi|is\s+waqt)\b[^.?!]{0,10}\b(?:time|waqt|fursat)\b[^.?!]{0,6}\bnahi\b"
    r"|\bmeeting\s+mein\b|\bgaari\s+chala\w*|\bdrive\s+kar\s+raha\b|\babhi\s+baat\s+nahi\b|\babhi\s+nahi\b"
)
_CALLBACK = _r(
    r"\b(?:baad\s+mein|phir|kal|parson|shaam|subah|dopehar|raat|\d{1,2}\s*baje)\b[^.?!]{0,20}"
    r"\b(?:call|phone|baat|rabta)\b[^.?!]{0,10}\b(?:karna|karein|kar\s+lena|kar\s+lein|karo|kar\s+dena|kar\s+lijiye|kar\s+lein)\b"
)
_BUY = _r(
    r"\b(?:lena|leni|khareedna|purchase\s+karna|buy\s+karna)\s+(?:hai|hain|chahta|chahiye)\b"
    r"|\b(?:le\s+lunga|le\s+lungi|le\s+lenge|khareed\s+lunga|khareed\s+lenge|order\s+kar\s+do|order\s+karna)\b"
)
_TEST_DRIVE = _r(r"\btest\s*drive\b")
_VISIT = _r(
    r"\b(?:demo|visit|appointment|showroom|meeting)\b[^.?!]{0,15}\b(?:chahiye|karna|book|dikha|aana|chahta|karwa|aa|aaunga|aaungi|rakh)\w*"
)
_COME_SEE = _r(r"\b(?:dekhne|milne)\s+(?:aa|aana|aaon|aaun|aaunga|aaungi|aa\s+(?:sakta|sakti|sakte|jaun|jaunga|jaungi))\b"
               r"|\b(?:showroom|office|store|dukaan)\s+(?:aa|aana|aaon|aaunga|aaungi|aa\s+sakta|aa\s+jaun)\w*")
_BOOK = _r(r"\bbook\s+(?:kar|karo|karna|karwa|kar\s+do|kar\s+dein)\w*")
_POSITIVE = _r(
    r"\b(?:acha|achi|behtareen|zabardast|kamaal|pasand|perfect|zaberdast)\b[^.?!]{0,8}\b(?:hai|lag|aaya|aayi|laga|lagi|hain)\b"
    r"|\b(?:interest|dilchaspi)\s+hai\b|\binterested\s+hoon\b"
)
_MORE = _r(
    r"\b(?:mazeed|tafseel|maloomat|details?)\b|\b(?:aur|zara|thora|thori|kuch)\s+batao\b|\bbatao\b"
)
_PRICE = _r(r"\b(?:qeemat|price|kitne\s+ka|kitne\s+ki|kitne\s+mein|kitna|rate|daam)\b")
_INSTALLMENT = _r(r"\b(?:qist|lease|leasing|financ\w*|easy\s+payment)\b")
_WARRANTY = _r(r"\b(?:warranty|guarantee|guaranty)\b")
_AVAILABLE = _r(r"\b(?:available|stock|mil\s+jayegi|mil\s+jayega|milegi|milega|mil\s+sakti|mil\s+sakta|maujood)\b")
_DELIVERY = _r(r"\bdelivery\b")
_RECOMMEND = _r(r"\b(?:recommend|suggest|kaun\s+si|konsi|kon\s+si|kaunsa|konsa|kaun\s+sa|mashwara\s+dein)\b")
_CHEAPER = _r(r"\b(?:sasta|kam\s+(?:price|qeemat|budget)\s+(?:wali|wala))\b")
_CONFUSED = _r(
    r"\bsamajh\b[^.?!]{0,8}\bnahi\b|\bkya\s+matlab\b|\bmatlab\s+kya\b|\b(?:dobara|phir\s+se)\s+(?:batao|bolo|kahein|bataen)\b"
)
_ANGRY = _r(
    r"\b(?:bakwas|faltu|bewakoof|ghussa|jhoot)\b|\bdimagh\s+(?:kharab|mat)\b|\bkya\s+mazaq\b|\bbaar\s+baar\b"
    r"|\bnumber\s+kahan\s+se\b|\btang\s+(?:mat|na)?\s*kar\w*|\bpareshan\s+(?:mat|na)?\s*kar\w*"
)
_HURRIED = _r(r"\bjaldi\b|\bshort\s+mein\b|\bmukhtasar\b|\bseedha\s+(?:point|baat)\b|\bwaqt\s+kam\b")
_WHO = _r(r"\b(?:kaun|kon)\s+(?:bol|hai|ho)\b|\baap\s+kaun\b|\bkis\s+(?:liye|silsile)\b|\bkyun\s+call\b")
_IS_ME = _r(
    r"\bmain\s+(?:hi\s+)?(?:hoon|bol\s+raha|bol\s+rahi)\b|^\W*(?:ji\s+|haan\s+)?(?:bol\s+raha|bol\s+rahi|boliye|farmaiye)\b"
)
_NOT_ME = _r(
    r"\b(?:ghalat|galat|wrong)\s+number\b|\b(?:woh|wo)\s+(?:ghar\s+par|yahan|abhi)\s+nahi\b|\bunka\s+number\s+nahi\b"
    r"|\bmain\s+\w+\s+nahi\s+hoon\b|\bis\s+naam\s+ka\s+koi\b"
)
_THANKS = _r(r"\b(?:shukriya|meherbani|thank)\w*")
_BYE = _r(r"\b(?:khuda\s+hafiz|allah\s+hafiz|fi\s+aman\s*illah)\b")
_NOTHING_ELSE = _r(r"\b(?:aur\s+kuch\s+nahi|bas\s+itna\s+hi|bas\s+itna|aur\s+koi\s+sawal\s+nahi)\b|^\W*bas\W*$")
_GREETING = _r(r"\b(?:assalam\w*|salam|aoa|walaikum\w*|wa\s+alaikum\w*)\b")

_NEED = _r(
    r"\b(?:mujhe|humein|hamein)\b\s+(?P<what>[^.?!,]{1,40}?)\s+(?:chahiye|chahta|dhoond\s+raha|dhoond\s+rahi|dekh\s+raha|dekh\s+rahi)\b"
    r"|^(?P<what2>[a-z0-9][^.?!,]{0,30}?)\s+chahiye\b"
)
_NEED_WORDS = {
    "ek": "a", "koi": "a", "achi": "good", "acha": "good", "nayi": "new", "naya": "new", "nai": "new", "purani": "used",
    "purana": "used", "choti": "small", "chota": "small", "bari": "big", "bara": "big", "sasti": "cheap", "sasta": "cheap",
    "gaari": "car", "family": "family", "ke": "", "liye": "for it", "wali": "", "wala": "",
}


def _need(n: str) -> str | None:
    m = _NEED.search(n)
    if not m:
        return None
    what = (m.group("what") or m.group("what2") or "").strip()
    if not what or _NEGATION.search(what) or re.search(r"\b(?:details?|tafseel|maloomat|time|waqt|discount|madad)\b", what):
        return None
    words = [_NEED_WORDS.get(w, w) for w in what.split()]
    english = " ".join(w for w in words if w)
    return f"I need {english}." if english else None


def gloss(text: str) -> str:
    """English for the Roman Urdu phrasings found in `text`; empty when there are none.

    English messages get nothing: the rules already read them."""
    lang = detect(text)
    if lang is not Language.ROMAN_URDU:
        return ""
    n = normalize(text)
    hints: list[str] = []
    add = hints.append

    if _STOP.search(n):
        add("don't call me now." if _STOP_FOR_NOW.search(n) and not _STOP_FOR_GOOD.search(n) else "don't call me.")
    if _HUMAN.search(n) and not re.search(r"\bnahi\b", n):
        add("connect me to a person.")
    if _NOT_ME.search(n):
        add("wrong number.")
    elif _IS_ME.search(n):
        add("yes, speaking.")
    if _WHO.search(n):
        add("who is this?")
    if _GO_AHEAD.match(n):
        add("yes, go ahead.")
    elif _SHORT_NO.match(n):
        add("no thanks.")
    elif _YES.match(n) and not _NEGATION.search(n):
        add("yes.")
    if _NOT_INTERESTED.search(n) and not _BUT.search(n) and not _BUSY.search(n):
        add("i'm not interested.")
    if _EXPENSIVE.search(n):
        add("it's too expensive.")
    if _DISCOUNT.search(n):
        add("any discount?")
    if _LATER_MYSELF.search(n):
        add("maybe later.")
    elif _NEEDS_TIME.search(n):
        add("i need some time to think about it.")
    if _CONSULT.search(n):
        add("i need to discuss it with my family.")
    if _BUSY.search(n):
        add("i'm busy right now.")
    when = _when(n)
    if _CALLBACK.search(n) and not _LATER_MYSELF.search(n):
        add(" ".join(["call me back", *when]) + ".")
    elif when:
        add(" ".join(when) + ".")
    negated = bool(_NEGATION.search(n))
    if _BUY.search(n) and not negated:
        add("i want to buy it.")
    if _TEST_DRIVE.search(n) and not negated:
        add("i'd like to book a test drive.")
    elif (_VISIT.search(n) or _COME_SEE.search(n)) and not negated:
        add("i'd like to book a visit.")
    elif _BOOK.search(n) and not negated:
        add("please book it.")
    if _POSITIVE.search(n) and not negated:
        add("sounds good, i'm interested.")
    if need := _need(n):
        add(need)
    if _PRICE.search(n):
        add("what is the price?")
    if _INSTALLMENT.search(n):
        add("can i pay in installments? what is the payment plan?")
    if _WARRANTY.search(n):
        add("what about the warranty?")
    if _AVAILABLE.search(n):
        add("is it available?")
    if _DELIVERY.search(n):
        add("what about delivery?")
    if _RECOMMEND.search(n):
        add("which one do you recommend?")
    if _CHEAPER.search(n):
        add("do you have something cheaper?")
    if _MORE.search(n) and not negated and not _GO_AHEAD.match(n):
        add("tell me more.")
    found = amounts(n)
    if found:
        top = max(found)
        add(f"my budget is Rs {top}." if _BUDGET_WORDS.search(n) else f"Rs {top}.")
    if _CONFUSED.search(n):
        add("i don't understand.")
    if _ANGRY.search(n):
        add("this is annoying, leave me alone.")
    if _HURRIED.search(n):
        add("make it quick.")
    if _NOTHING_ELSE.search(n):
        add("nothing else.")
    if _THANKS.search(n) and "no thanks." not in hints:
        add("thank you.")
    if _BYE.search(n):
        add("bye.")
    if _GREETING.search(n):
        add("hello.")  # last: "yes, speaking." must stay the start of the answer
    return " ".join(hints)


def understood(text: str) -> str:
    """What the sales rules should read for this customer message.

    English: the message itself. Roman Urdu: the English hints, and for longer messages the
    original words after them (product names and numbers stay readable). A short reply
    ("nahi shukriya") becomes only its hint, so "no thanks." reads as the whole answer."""
    from app.sales.signals import clean

    said = clean(text)
    hints = gloss(said)
    if not hints:
        return said
    if len(said.split()) <= 4 and all(h in _WHOLE_ANSWERS for h in re.split(r"(?<=[.?!])\s+", hints)):
        return hints
    return f"{hints} {said}"


# Hints that are a whole short answer by themselves; any other hint keeps the customer's words
# next to it, so a product name ("Corolla ki price?") is never lost.
_WHOLE_ANSWERS = frozenset({"yes.", "yes, go ahead.", "no thanks.", "thank you.", "bye.", "nothing else.", "hello.", "yes, speaking.",
                            "i'm not interested.", "i'm busy right now.", "i don't understand."})
