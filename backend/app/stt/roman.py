"""Speech recognised as Hindi (Devanagari script) written as Roman Urdu.

Spoken Urdu and Hindi sound the same in everyday speech, and Whisper writes Devanagari for
it far more faithfully than it writes Latin letters ("बिल्कुल आप का बजट कितना है" against
"Bill cool, hop kabadjit"). Devanagari is written as it sounds, so it can be turned into
Roman Urdu letter by letter (the way Pakistani customers type it: "aap", "kitna", "shukriya").
Nothing is guessed: Latin text, digits and punctuation pass through unchanged."""

from __future__ import annotations

import re

_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "ऍ": "e", "ऑ": "o",
}
_SIGNS = {  # vowel signs after a consonant
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॅ": "e", "ॉ": "o",
}
_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "f", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "w", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
}
# With a nukta: the Urdu sounds.
_NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "फ": "f", "ड": "r", "ढ": "rh", "य": "y"}
_PRECOMPOSED = {"क़": "क\u093c", "ख़": "ख\u093c", "ग़": "ग\u093c", "ज़": "ज\u093c", "ड़": "ड\u093c", "ढ़": "ढ\u093c", "फ़": "फ\u093c", "य़": "य\u093c"}
_VIRAMA, _NUKTA_SIGN = "\u094d", "\u093c"
_NASAL = {"ं": "n", "ँ": "n", "ः": "h"}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI.search(text))


def _units(word: str) -> list[tuple[str, str | None]]:
    """(consonant sound, vowel) per syllable; vowel None = inherent "a", "" = none (virama)."""
    out: list[tuple[str, str | None]] = []
    i = 0
    while i < len(word):
        ch = word[i]
        if ch in _CONSONANTS:
            sound = _CONSONANTS[ch]
            if i + 1 < len(word) and word[i + 1] == _NUKTA_SIGN:
                sound = _NUKTA.get(ch, sound)
                i += 1
            vowel: str | None = None
            if i + 1 < len(word) and word[i + 1] in _SIGNS:
                vowel = _SIGNS[word[i + 1]]
                i += 1
            elif i + 1 < len(word) and word[i + 1] == _VIRAMA:
                vowel = ""
                i += 1
            out.append((sound, vowel))
        elif ch in _VOWELS:
            out.append(("", _VOWELS[ch]))
        elif ch in _NASAL:
            out.append((_NASAL[ch], ""))
        else:
            out.append((ch, ""))
        i += 1
    return out


def _word(word: str) -> str:
    units = _units(word)

    def sounded(n: int) -> bool:
        """Unit n is a consonant whose vowel is really said."""
        if n >= len(units) or units[n][0] in ("", "n", "h") and units[n][1] == "":
            return False
        vowel = units[n][1]
        return bool(vowel) or (vowel is None and n != len(units) - 1)

    letters: list[str] = []
    for n, (sound, vowel) in enumerate(units):
        if vowel is not None:
            letters.append(sound + vowel)
            continue
        # The inherent "a" is not said at the end of a word, nor between a vowel and a
        # consonant that carries its own vowel: "समझा" -> "samjha", "करते" -> "karte".
        after_vowel = n > 0 and (units[n - 1][1] is None or bool(units[n - 1][1]))
        drop = n > 0 and (n == len(units) - 1 or (after_vowel and sounded(n + 1)))
        letters.append(sound if drop else sound + "a")
    out = "".join(letters)
    return re.sub(r"en$", "ein", out) if word.endswith(("ें", "ें")) else out


def to_roman(text: str) -> str:
    """Devanagari words to Roman Urdu; everything else unchanged."""
    if not has_devanagari(text):
        return text
    for composed, parts in _PRECOMPOSED.items():
        text = text.replace(composed, parts)
    text = text.translate(_DIGITS).replace("।", ".").replace("॥", ".")
    # "ॐ" is not speech: Whisper writes it over noise ("ॐ ॐ ॐ" for a crackling line).
    text = text.replace("\u0950", "").replace("\u0970", "")
    text = re.sub(r"[\u0900-\u097F]+", lambda m: _word(m.group()), text)
    # A vowel sign or nasal left on its own, glued to a Latin word by Whisper ("jiोn"): its sound.
    return re.sub(r"[\u0900-\u097F]", lambda m: _SIGNS.get(m.group(), _NASAL.get(m.group(), "")), text)
