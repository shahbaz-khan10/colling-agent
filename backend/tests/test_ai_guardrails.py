from __future__ import annotations

import pytest

from app.ai.prompts import VERIFICATION_RESPONSE
from app.ai.safety import ResponseShaper, check_sentence, split_sentences, to_plain_speech


def shaper(*, sentences: int = 3, chars: int = 350, knowledge: bool = False) -> ResponseShaper:
    return ResponseShaper(max_sentences=sentences, max_chars=chars, has_verified_knowledge=knowledge)


def test_plain_speech_removes_markdown_links_and_emoji() -> None:
    raw = "## Plans\n- **Basic** plan\n- See [our site](https://x.test) 😀\n`code` here https://y.test"
    assert to_plain_speech(raw) == "Plans Basic plan See our site code here"


def test_split_sentences_handles_punctuation_and_newlines() -> None:
    assert split_sentences('Hello there. How are you?\nFine! "Great." Ok') == [
        "Hello there.",
        "How are you?",
        "Fine!",
        '"Great."',
        "Ok",
    ]


def test_reply_is_cut_at_max_sentences() -> None:
    outcome = shaper(sentences=2).shape("One. Two. Three. Four.")
    assert outcome.text == "One. Two."
    assert outcome.truncated and not outcome.guardrail_triggered


def test_reply_is_cut_at_max_chars_on_sentence_boundary() -> None:
    outcome = shaper(chars=25).shape("This is sentence one. This is sentence two.")
    assert outcome.text == "This is sentence one."
    assert outcome.truncated


def test_single_overlong_sentence_is_cut_at_a_word() -> None:
    outcome = shaper(chars=60).shape("word " * 40)
    assert len(outcome.text) <= 61 and outcome.text.endswith(".")
    assert outcome.truncated


@pytest.mark.parametrize(
    ("sentence", "rule"),
    [
        ("The premium plan is $49 per month.", "price"),
        ("It costs 120 dollars.", "price"),
        ("It is priced at 99.", "price"),
        ("It comes with a 2-year warranty.", "warranty"),
        ("Good news, it's in stock.", "stock"),
        ("I can give you a special discount today.", "discount"),
        ("You get 20% off if you sign up now.", "discount"),
        ("I've placed the order for you.", "action_claim"),
        ("Your order has been confirmed.", "action_claim"),
        ("I'll send you an email with the details.", "action_claim"),
        ("I just booked your demo.", "action_claim"),
    ],
)
def test_unverified_claims_are_detected(sentence: str, rule: str) -> None:
    assert rule in check_sentence(sentence, has_verified_knowledge=False)


@pytest.mark.parametrize(
    "sentence",
    [
        "I don't have verified pricing for that plan.",
        "I cannot place or confirm orders.",
        "I haven't sent anything to you.",
        "I can't confirm whether it is in stock.",
        "Would you like to hear about the features?",
        "We could talk about it in 2 minutes.",
    ],
)
def test_safe_sentences_are_not_flagged(sentence: str) -> None:
    assert check_sentence(sentence, has_verified_knowledge=False) == []


def test_prices_are_allowed_when_verified_knowledge_was_supplied() -> None:
    assert check_sentence("The premium plan is $49 per month.", has_verified_knowledge=True) == []
    # Discounts and action claims are never allowed.
    assert check_sentence("I can give you a discount.", has_verified_knowledge=True) == ["discount"]


def test_violation_keeps_earlier_sentences_and_appends_verification() -> None:
    outcome = shaper().shape("Great question. It costs $49 a month. You will love it.")
    assert outcome.text == f"Great question. {VERIFICATION_RESPONSE}"
    assert outcome.triggered_rules == ["price"]


def test_streaming_emits_only_complete_sentences() -> None:
    s = shaper()
    assert s.feed("Hello th") == []
    assert s.feed("ere. How can") == ["Hello there."]
    assert s.feed(" I help?") == []
    tail, outcome = s.finish()
    assert tail == ["How can I help?"]
    assert outcome.text == "Hello there. How can I help?"


def test_streaming_stops_on_violation() -> None:
    s = shaper()
    emitted = s.feed("Sure thing. It's $30. ")
    assert emitted == ["Sure thing.", VERIFICATION_RESPONSE]
    assert s.stopped
    assert s.feed("More text. ") == []
    _, outcome = s.finish()
    assert outcome.text == f"Sure thing. {VERIFICATION_RESPONSE}"


def test_empty_model_output_falls_back_to_verification() -> None:
    outcome = shaper().shape("   **   ")
    assert outcome.text == VERIFICATION_RESPONSE
    assert outcome.triggered_rules == ["empty_response"]


def test_rupee_prices_in_lakh_and_crore_are_checked_like_any_price() -> None:
    from decimal import Decimal

    from app.ai.safety import VerifiedFacts
    from app.ai.safety.guardrails import money_amounts

    facts = VerifiedFacts(prices=frozenset({Decimal("5499000"), Decimal("2650000"), Decimal("13500000")}))
    for said in (
        "Rs 54 lakh 99 thousand", "Rs 54 lakh, 99 thousand", "Rs 26.5 lakh", "Rs 1 crore 35 lakh",
        "twenty six lakh fifty thousand rupees",
    ):
        assert check_sentence(f"It costs {said}.", has_verified_knowledge=True, facts=facts) == [], said
    assert money_amounts("It costs Rs 54 lakh 99 thousand.") == [Decimal("5499000")]
    assert check_sentence("It costs Rs 60 lakh.", has_verified_knowledge=True, facts=facts) == ["price"]
    # A wrong conversion said in words is caught too: 54 lakh 99 thousand is not "five lakh forty-nine thousand".
    for wrong in ("It is Rs five lakh forty-nine thousand.", "It costs five lakh forty-nine thousand and has five seats."):
        assert check_sentence(wrong, has_verified_knowledge=True, facts=facts) == ["price"], wrong
    assert money_amounts("It is priced at one of the lowest levels.") == []
    assert money_amounts("It has a 2 thousand km service and does 16 km per litre.") == []
