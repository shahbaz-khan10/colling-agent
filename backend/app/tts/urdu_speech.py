"""Roman Urdu made ready for a voice that speaks Urdu/Hindi (Kokoro "hi" voices).

Such voices read Devanagari, which is written the way it is said; Roman Urdu has no fixed
spelling ("gaari", "gari", "garhi"). Known Roman Urdu words become Devanagari: first from a
word list (the common words of a sales call, with the Urdu sounds q, kh, gh, z, f marked),
then, for other words that are clearly Urdu, letter by letter. Every other word is left in
Latin letters: product names, "budget", "test drive" are said in English, as Pakistanis say
them. Digits are left as digits; the voice reads them as Urdu numbers.

Only the spoken form changes: transcripts and the screen keep the Roman Urdu text.
"""

from __future__ import annotations

import re

from app.sales.language import _MARKERS, _ONE_SPELLING

# Roman Urdu (one spelling, as app.sales.language.normalize writes it) -> Devanagari.
WORDS: dict[str, str] = {
    # people, greetings, politeness
    "assalam": "अस्सलाम", "assalamu": "अस्सलामु", "alaikum": "अलैकुम", "o": "ओ", "walaikum": "वालैकुम",
    "salam": "सलाम", "khuda": "ख़ुदा", "hafiz": "हाफ़िज़", "allah": "अल्लाह", "inshallah": "इंशाअल्लाह",
    "mashallah": "माशाअल्लाह", "shukriya": "शुक्रिया", "meharbani": "मेहरबानी", "maaf": "माफ़", "maafi": "माफ़ी",
    "kijiye": "कीजिए", "kijiyega": "कीजिएगा", "ji": "जी", "jee": "जी", "janab": "जनाब", "sahab": "साहब",
    "sahib": "साहिब", "sahiba": "साहिबा", "begum": "बेगम", "bhai": "भाई", "baji": "बाजी", "aadab": "आदाब",
    # pronouns
    "main": "मैं", "mein": "में", "hum": "हम", "ham": "हम", "aap": "आप", "ap": "आप", "tum": "तुम",
    "mujhe": "मुझे", "mujh": "मुझ", "humein": "हमें", "hamein": "हमें", "aapko": "आपको", "aapka": "आपका",
    "aapki": "आपकी", "aapke": "आपके", "mera": "मेरा", "meri": "मेरी", "mere": "मेरे", "hamara": "हमारा",
    "hamari": "हमारी", "hamare": "हमारे", "yeh": "ये", "ye": "ये", "woh": "वो", "wo": "वो", "is": "इस",
    "us": "उस", "in": "इन", "un": "उन", "inhein": "इन्हें", "unhein": "उन्हें", "apna": "अपना", "apni": "अपनी",
    "apne": "अपने", "kis": "किस", "jis": "जिस", "sab": "सब", "koi": "कोई", "kuch": "कुछ", "kisi": "किसी",
    # little words
    "ka": "का", "ki": "की", "ke": "के", "ko": "को", "se": "से", "par": "पर", "pe": "पे", "tak": "तक",
    "aur": "और", "ya": "या", "bhi": "भी", "hi": "ही", "to": "तो", "toh": "तो", "na": "ना", "nahi": "नहीं",
    "nahin": "नहीं", "mat": "मत", "haan": "हाँ", "han": "हाँ", "jo": "जो", "agar": "अगर", "lekin": "लेकिन",
    "magar": "मगर", "phir": "फिर", "ab": "अब", "abhi": "अभी", "kab": "कब", "jab": "जब", "kya": "क्या",
    "kyun": "क्यों", "kyunke": "क्योंकि", "kaise": "कैसे", "kaisa": "कैसा", "kaisi": "कैसी", "kaun": "कौन",
    "konsa": "कौनसा", "konsi": "कौनसी", "kahan": "कहाँ", "yahan": "यहाँ", "wahan": "वहाँ", "kitna": "कितना",
    "kitni": "कितनी", "kitne": "कितने", "itna": "इतना", "itni": "इतनी", "itne": "इतने", "sirf": "सिर्फ़",
    "bas": "बस", "zara": "ज़रा", "bilkul": "बिल्कुल", "zaroor": "ज़रूर", "shayad": "शायद", "ek": "एक",
    "do": "दो", "teen": "तीन", "chaar": "चार", "char": "चार", "paanch": "पाँच", "dono": "दोनों", "sath": "साथ",
    "saath": "साथ", "liye": "लिए", "baare": "बारे", "silsile": "सिलसिले", "wala": "वाला", "wali": "वाली",
    "wale": "वाले", "walay": "वाले", "jaisa": "जैसा", "jaisi": "जैसी", "jaise": "जैसे", "taake": "ताकि",
    "balke": "बल्कि", "pehle": "पहले", "baad": "बाद", "andar": "अंदर", "bahar": "बाहर", "upar": "ऊपर",
    # verbs
    "hai": "है", "hain": "हैं", "hoon": "हूँ", "ho": "हो", "tha": "था", "thi": "थी", "the": "थे", "thay": "थे",
    "hoga": "होगा", "hogi": "होगी", "honge": "होंगे", "hota": "होता", "hoti": "होती", "hote": "होते",
    "raha": "रहा", "rahi": "रही", "rahe": "रहे", "karna": "करना", "karne": "करने", "karni": "करनी",
    "karo": "करो", "karein": "करें", "karen": "करें", "kar": "कर", "karta": "करता", "karti": "करती",
    "karte": "करते", "karunga": "करूँगा", "karungi": "करूँगी", "karenge": "करेंगे", "kiya": "किया",
    "kiye": "किए", "karwa": "करवा", "karwao": "करवाओ", "karwana": "करवाना",
    "sakta": "सकता", "sakti": "सकती", "sakte": "सकते", "sakein": "सकें", "chahiye": "चाहिए", "chahta": "चाहता",
    "chahti": "चाहती", "chahte": "चाहते", "chahenge": "चाहेंगे", "bataun": "बताऊँ", "batao": "बताओ",
    "bataiye": "बताइए", "batayein": "बताएँ", "bataen": "बताएँ", "bata": "बता", "batana": "बताना",
    "batata": "बताता", "batati": "बताती", "batate": "बताते", "bol": "बोल", "boliye": "बोलिए", "bolo": "बोलो",
    "dekh": "देख", "dekhna": "देखना", "dekhne": "देखने", "dekhta": "देखता", "dekhte": "देखते",
    "dekhiye": "देखिए", "dekhein": "देखें", "aa": "आ", "aana": "आना", "aane": "आने", "aaiye": "आइए",
    "aayein": "आएँ", "aaenge": "आएँगे", "aayenge": "आएँगे", "aata": "आता", "aati": "आती", "aate": "आते",
    "aaya": "आया", "aayi": "आई", "ja": "जा", "jana": "जाना", "jaane": "जाने", "jaata": "जाता", "jaati": "जाती",
    "jaate": "जाते", "jayega": "जाएगा", "jayegi": "जाएगी", "jayenge": "जाएँगे", "gaya": "गया", "gayi": "गई",
    "gaye": "गए", "de": "दे", "dena": "देना", "dein": "दें", "deta": "देता", "deti": "देती", "dete": "देते",
    "dunga": "दूँगा", "doonga": "दूँगा", "denge": "देंगे", "diya": "दिया", "le": "ले", "lena": "लेना",
    "lein": "लें", "leta": "लेता", "leti": "लेती", "lete": "लेते", "lunga": "लूँगा", "lenge": "लेंगे",
    "liya": "लिया", "mil": "मिल", "milna": "मिलना", "milega": "मिलेगा", "milegi": "मिलेगी", "milenge": "मिलेंगे",
    "milta": "मिलता", "milti": "मिलती", "milte": "मिलते", "samajh": "समझ", "samajhta": "समझता",
    "samajhti": "समझती", "samajhte": "समझते", "samjha": "समझा", "soch": "सोच", "sochna": "सोचना",
    "sochte": "सोचते", "sun": "सुन", "suniye": "सुनिए", "sunein": "सुनें", "lagta": "लगता", "lagti": "लगती",
    "lagte": "लगते", "lag": "लग", "rakh": "रख", "rakhein": "रखें", "rakhte": "रखते", "chal": "चल",
    "chalti": "चलती", "chalta": "चलता", "chalte": "चलते", "chalo": "चलो", "chalega": "चलेगा", "pata": "पता",
    "guzre": "गुज़रे", "khareedna": "ख़रीदना", "khareed": "ख़रीद", "khareedne": "ख़रीदने", "bhej": "भेज",
    "bhejta": "भेजता", "bhejenge": "भेजेंगे", "uthaiye": "उठाइए", "rok": "रोक",
    "intezar": "इंतज़ार", "pasand": "पसंद", "farmaiye": "फ़रमाइए", "hata": "हटा", "hatadein": "हटा दें",
    # sales words
    "gaari": "गाड़ी", "gaariyan": "गाड़ियाँ", "gaariyon": "गाड़ियों", "qeemat": "क़ीमत", "paise": "पैसे",
    "rupay": "रुपये", "rupees": "रुपीज़", "rs": "रुपये", "lakh": "लाख", "crore": "करोड़", "hazar": "हज़ार",
    "sau": "सौ", "qist": "क़िस्त", "qiston": "क़िस्तों", "mehnga": "महँगा", "mehngi": "महँगी", "mehnge": "महँगे",
    "sasta": "सस्ता", "sasti": "सस्ती", "saste": "सस्ते", "kam": "कम", "zyada": "ज़्यादा", "behtar": "बेहतर",
    "acha": "अच्छा", "achi": "अच्छी", "ache": "अच्छे", "bura": "बुरा", "naya": "नया", "nayi": "नई", "naye": "नए",
    "purana": "पुराना", "bara": "बड़ा", "bari": "बड़ी", "bare": "बड़े", "chhota": "छोटा", "chhoti": "छोटी",
    "chhote": "छोटे", "bohat": "बहुत", "thora": "थोड़ा", "thori": "थोड़ी", "thore": "थोड़े", "zaroorat": "ज़रूरत",
    "zaroori": "ज़रूरी", "tafseel": "तफ़सील", "maloomat": "मालूमात", "maloom": "मालूम", "mazeed": "मज़ीद",
    "faida": "फ़ायदा", "fayda": "फ़ायदा", "khaas": "ख़ास", "khasiyat": "ख़ासियत", "masla": "मसला",
    "mushkil": "मुश्किल", "aasan": "आसान", "theek": "ठीक", "sahi": "सही", "ghalat": "ग़लत", "pakka": "पक्का",
    "dastyab": "दस्तयाब", "maujood": "मौजूद", "khatam": "ख़त्म", "khareedari": "ख़रीदारी", "dukaan": "दुकान",
    "dafter": "दफ़्तर", "daftar": "दफ़्तर", "shahar": "शहर", "ghar": "घर", "gharwalon": "घरवालों",
    "khandan": "ख़ानदान", "family": "फ़ैमिली", "bachon": "बच्चों", "bachay": "बच्चे", "bache": "बच्चे",
    "log": "लोग", "logon": "लोगों", "insaan": "इंसान", "banda": "बंदा", "sawal": "सवाल", "jawab": "जवाब",
    "masroof": "मसरूफ़", "fursat": "फ़ुर्सत", "mauqa": "मौक़ा", "faisla": "फ़ैसला", "mashwara": "मशवरा",
    "baat": "बात", "baatein": "बातें", "kaam": "काम", "cheez": "चीज़", "rang": "रंग", "safar": "सफ़र",
    "tel": "तेल", "petrol": "पेट्रोल", "mileage": "माइलेज", "intikhab": "इंतख़ाब", "ummeed": "उम्मीद",
    "yaqeen": "यक़ीन", "fikar": "फ़िक्र", "fikr": "फ़िक्र", "awaaz": "आवाज़", "saaf": "साफ़",
    "dobara": "दोबारा", "phone": "फ़ोन", "call": "कॉल", "salah": "सलाह", "sahulat": "सहूलत",
    "rabta": "राब्ता", "tareeqa": "तरीक़ा", "hafte": "हफ़्ते", "hafta": "हफ़्ता", "mahina": "महीना",
    "mahine": "महीने", "saal": "साल", "din": "दिन", "waqt": "वक़्त", "munasib": "मुनासिब", "lamha": "लम्हा",
    "second": "सेकंड", "minute": "मिनट",
    # time and days
    "aaj": "आज", "kal": "कल", "parson": "परसों", "subah": "सुबह", "dopehar": "दोपहर", "shaam": "शाम",
    "raat": "रात", "baje": "बजे", "sadhe": "साढ़े", "sawa": "सवा", "paune": "पौने", "dedh": "डेढ़",
    "dhai": "ढाई", "peer": "पीर", "pir": "पीर", "mangal": "मंगल", "budh": "बुध", "jumerat": "जुमेरात",
    "juma": "जुमा", "itwaar": "इतवार", "jaldi": "जल्दी", "der": "देर", "fauran": "फ़ौरन",
    "aainda": "आइंदा", "baqi": "बाक़ी",
    "paas": "पास", "pas": "पास", "yahi": "यही", "wohi": "वही", "wahi": "वही", "bhejwa": "भिजवा",
    "bhijwa": "भिजवा", "seedha": "सीधा", "khud": "ख़ुद", "sakoon": "सुकून", "sukoon": "सुकून",
    "arz": "अर्ज़", "hazir": "हाज़िर", "khidmat": "ख़िदमत", "tashreef": "तशरीफ़", "laiye": "लाइए",
    "showroom": "शोरूम", "number": "नंबर",
}

# Letter by letter, for Urdu words the list does not have. Longest first.
_CONSONANTS = [
    ("chh", "छ"), ("kh", "ख़"), ("gh", "ग़"), ("ch", "च"), ("jh", "झ"), ("th", "थ"), ("dh", "ध"), ("ph", "फ"),
    ("bh", "भ"), ("sh", "श"), ("zh", "झ़"), ("rh", "ढ़"),
    ("k", "क"), ("g", "ग"), ("j", "ज"), ("t", "त"), ("d", "द"), ("n", "न"), ("p", "प"), ("b", "ब"), ("m", "म"),
    ("y", "य"), ("r", "र"), ("l", "ल"), ("w", "व"), ("v", "व"), ("s", "स"), ("h", "ह"), ("q", "क़"), ("z", "ज़"),
    ("f", "फ़"), ("c", "क"), ("x", "क्स"),
]
_VOWELS = [  # (roman, after a consonant, at the start)
    ("aa", "ा", "आ"), ("ai", "ै", "ऐ"), ("au", "ौ", "औ"), ("ee", "ी", "ई"), ("ei", "ै", "ऐ"), ("oo", "ू", "ऊ"),
    ("ou", "ौ", "औ"), ("a", "", "अ"), ("i", "ि", "इ"), ("u", "ु", "उ"), ("e", "े", "ए"), ("o", "ो", "ओ"),
]
_VIRAMA = "्"
_LONG = {"ा": "ा", "ि": "ी", "ु": "ू"}  # a word-final short vowel is said long: "chahi" -> "चाही"
_URDU_ENDINGS = re.compile(r"(?:iye|iyega|ein|aiye|enge|engi|unga|ungi|oonga|wana|wani|wane|iyan|iyon|aat|aar)$")


def _letters(word: str) -> str:
    out: list[str] = []
    i, after_consonant = 0, False
    while i < len(word):
        vowel = next((v for v in _VOWELS if word.startswith(v[0], i)), None)
        if vowel is not None:
            roman, sign, alone = vowel
            out.append(sign if after_consonant else alone)
            i += len(roman)
            after_consonant = False
            continue
        cons = next((c for c in _CONSONANTS if word.startswith(c[0], i)), None)
        if cons is None:
            i += 1
            continue
        if after_consonant:
            out.append(_VIRAMA)  # two consonants together: a cluster ("kitna" -> "कित्ना")
        out.append(cons[1])
        i += len(cons[0])
        after_consonant = True
    text = "".join(out)
    if word.endswith(("ain", "ein", "aan", "oon", "on", "in")) and text.endswith(("न", "्न")):
        text = text.removesuffix("न").removesuffix(_VIRAMA) + "ं"  # nasal end: "hain" -> "हैं"
    if text and text[-1] in _LONG:
        text = text[:-1] + _LONG[text[-1]]
    return text


def _is_urdu(word: str) -> bool:
    return word in _MARKERS or bool(_URDU_ENDINGS.search(word))


def _same_sound(a: str, b: str) -> bool:
    """Spellings of one word ("mujhy"/"mujhe", "chahye"/"chahiye"), not two words the
    spelling table joins for meaning ("kijiyega" -> "karein", "sasti" -> "sasta")."""
    return a[0] == b[0] and a[-1] in "aeiouy" and b[-1] in "aeiouy" and abs(len(a) - len(b)) <= 2 or a[:-1] == b[:-1]


def _speak_word(raw: str) -> str:
    word = raw.lower()
    if word in WORDS:
        return WORDS[word]
    one = _ONE_SPELLING.get(word, word)  # another spelling of a listed word ("mujhy" -> "mujhe")
    if one in WORDS and _same_sound(word, one):
        return WORDS[one]
    if _is_urdu(one):
        return _letters(one)
    return raw  # English (or a name): said as written


def to_speech(text: str) -> str:
    """Roman Urdu text, with its Urdu words in Devanagari and the rest unchanged."""
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: _speak_word(m.group()), text)
