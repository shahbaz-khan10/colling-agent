"""Word error rate with light normalisation (case, punctuation, common contractions)."""

from __future__ import annotations

import re

_CONTRACTIONS = {
    "i'm": "i am", "it's": "it is", "that's": "that is", "don't": "do not", "can't": "cannot",
    "i'd": "i would", "you're": "you are", "what's": "what is", "isn't": "is not", "won't": "will not",
}
_SPELLING = {"whats": "what is", "whatsapp": "whatsapp", "what's app": "whatsapp", "whats app": "whatsapp",
             "okay": "ok", "suv": "suv", "s u v": "suv"}


def normalize(text: str) -> list[str]:
    t = text.lower().replace("’", "'")
    t = re.sub(r"[^\w' ]+", " ", t)
    words = [_CONTRACTIONS.get(w, w) for w in t.split()]
    t = " ".join(words)
    for a, b in _SPELLING.items():
        t = re.sub(rf"\b{re.escape(a)}\b", b, t)
    t = t.replace("can not", "cannot")
    return [w.strip("'") for w in t.split() if w.strip("'")]


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1]


def wer(reference: str, hypothesis: str) -> tuple[int, int]:
    """(errors, reference words). An empty reference counts every hypothesis word as an error."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    return edit_distance(ref, hyp), len(ref)
