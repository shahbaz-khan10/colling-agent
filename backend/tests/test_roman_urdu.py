"""John with a customer who speaks Roman Urdu: language detection and switching, what the
customer means (safety requests first), the reply language, and John's own words checked by
the same guards as in English. Without the database."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any
from pathlib import Path

import json
import re

import pytest
from app.core.config import get_settings

from app.ai.safety import ResponseShaper
from app.ai.safety.guardrails import LEFT_OUT_RESPONSE_UR, VERIFICATION_RESPONSE_UR, check_sentence
from app.sales import signals
from app.sales.closing import CLAIMS_BOOKING, read_closing
from app.sales.language import Language, amounts, conversation_language, detect, understood
from app.sales.mood import Mood
from app.sales.mood import detect as mood
from app.sales.playbook import Objection, Playbook, Stage
from app.sales.service import GOODBYE, GOODBYE_UR, HUMAN_REPLY, HUMAN_REPLY_UR, SalesService
from app.sales.state import read
from app.telephony.intents import Intent, accepts_person
from app.telephony.intents import detect as intent
from app.telephony.opening import CallerProfile, CallOpening, OpeningTexts, profile_context


@dataclass
class Msg:
    role: str
    content: str
    sequence: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


def _conversation(*lines: str) -> list[Msg]:
    return [Msg("assistant" if i % 2 else "user", t, i + 1) for i, t in enumerate(lines)]


# --- which language ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Mujhe car chahiye.", "Meray paas 30 lakh ka budget hai.", "Kya aap installment par car dete hain?",
    "Mujhe thori details chahiye.", "Abhi paisay nahi hain.", "Main baad mein call karunga.",
    "Aap ki price bohat zyada hai.", "Hello, mujhe laptop chahiye.", "nahi shukriya", "ji haan",
    # spelling variations
    "Mujhy car chahye", "Ap kia bech rahe hain", "nai mujhe nahi chahiye", "kia ap ke paas sedan hai",
])
def test_roman_urdu_is_recognised_in_any_spelling(text: str) -> None:
    assert detect(text) is Language.ROMAN_URDU


@pytest.mark.parametrize("text", ["I want to buy a car.", "What is the price of the sedan?", "No thanks, I'm not interested."])
def test_english_stays_english(text: str) -> None:
    assert detect(text) is Language.ENGLISH
    assert understood(text) == signals.clean(text)  # English is read exactly as before


def test_urdu_script_and_unclear_messages() -> None:
    assert detect("مجھے گاڑی چاہیے") is Language.URDU
    assert detect("Around 150 thousand.") is None and detect("ok") is None and detect("Corolla") is None


def test_john_follows_the_customer_without_jumping_between_languages() -> None:
    # The example from the task: Roman Urdu at once, a mixed English answer keeps it.
    assert conversation_language(["Hello, mujhe laptop chahiye."]) is Language.ROMAN_URDU
    assert conversation_language(["Hello, mujhe laptop chahiye.", "Around 150 thousand."]) is Language.ROMAN_URDU
    # One English sentence is not a switch; two clear ones are.
    said = ["Mujhe car chahiye", "What is the mileage of this car?"]
    assert conversation_language(said) is Language.ROMAN_URDU
    assert conversation_language([*said, "And how much is the insurance per year?"]) is Language.ENGLISH
    # An English call stays English; a call set to start in Roman Urdu starts in it.
    assert conversation_language(["Hi", "I want a car"]) is Language.ENGLISH
    assert conversation_language([], Language.ROMAN_URDU) is Language.ROMAN_URDU


# --- safety: stop calling, a person -------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Mujhe dobara call mat karna", "mujhe call mat karo", "aainda is number par phone na karna", "mera number hata do",
    "Mujhy call mt kro", "mera number list se nikal dein",
])
def test_do_not_call_in_roman_urdu(text: str) -> None:
    assert intent(text) is Intent.STOP_CALLING


def test_only_a_time_is_no_do_not_call() -> None:
    assert intent("abhi call mat karo, kal shaam ko karna") is None


@pytest.mark.parametrize("text", ["kisi insaan se baat karwao", "mujhe manager se baat karni hai", "kisi bande se baat karwa dein"])
def test_asking_for_a_person_in_roman_urdu(text: str) -> None:
    assert intent(text) is Intent.HUMAN


def test_not_wanting_a_person_is_no_handover() -> None:
    assert intent("nahi, insaan se baat nahi karni") is None
    assert accepts_person("Would you like to speak with a colleague?", "ji haan")


def test_do_not_call_in_roman_urdu_stops_selling() -> None:
    state = read(_conversation("Mujhe car chahiye", "Aap ka budget kitna hai?", "mujhe dobara call mat karna"))
    assert state.stop_calling is not None


# --- what the customer means ---------------------------------------------------------------------


def test_budget_in_lakh_crore_and_hazar() -> None:
    assert amounts("mera budget 30 lakh hai") == [3_000_000]
    assert amounts("25 se 30 lakh") == [3_000_000]
    assert amounts("dedh crore") == [15_000_000] and amounts("150 hazar") == [150_000]
    assert amounts("tees lakh") == [3_000_000] and amounts("2.5 lakh") == [250_000]
    state = read(_conversation("Mujhe ek achi car chahiye, mera budget 25 se 30 lakh hai."))
    assert state.budget is not None and state.budget.amount == Decimal(3_000_000) and state.budget.currency == "PKR"
    asked = read(_conversation("Mujhe car chahiye", "Aap ka budget kitna hai?", "30 lakh"))
    assert asked.budget is not None and asked.budget.amount == Decimal(3_000_000)


def test_a_changed_budget_is_the_new_one() -> None:
    state = read(_conversation("mera budget 30 lakh hai", "Theek hai.", "nahi, mera budget ab 20 lakh tak hai"))
    assert state.budget is not None and state.budget.amount == Decimal(2_000_000)


@pytest.mark.parametrize(("text", "objection"), [
    ("Aap ki price bohat zyada hai.", Objection.TOO_EXPENSIVE),
    ("yeh to bohat mehngi hai", Objection.TOO_EXPENSIVE),
    ("Abhi paisay nahi hain.", Objection.TOO_EXPENSIVE),
    ("kuch discount mil sakta hai?", Objection.WANTS_DISCOUNT),
    ("aakhri price kya hai?", Objection.WANTS_DISCOUNT),
    ("mujhe sochna parega", Objection.NEEDS_TIME),
    ("ghar walon se mashwara karna hai", Objection.MUST_CONSULT),
    ("mujhe interest nahi hai", Objection.NOT_INTERESTED),
])
def test_objections_in_roman_urdu(text: str, objection: Objection) -> None:
    assert objection in signals.objections(understood(text))


def test_yes_no_and_refusals() -> None:
    assert signals.says_yes(understood("ji haan bilkul"))
    assert signals.short_no(understood("nahi shukriya"))
    assert signals.declines(understood("mujhe nahi chahiye"))
    state = read(_conversation("mujhe nahi chahiye"))
    assert state.declined is not None


def test_interest_and_questions() -> None:
    assert signals.wants_to_buy(understood("mujhe yeh car leni hai"))
    assert signals.asks_detail(understood("is ki qeemat kya hai?"))
    assert signals.asks_before_buying(understood("Kya aap installment par car dete hain?"))
    state = read(_conversation("Mujhe car chahiye"))
    assert state.needs and "car" in state.needs[0].evidence.quote  # the customer's own words are kept
    assert "Mujhe car chahiye" in state.needs[0].evidence.quote or state.needs[0].evidence.quote.startswith("Mujhe")


def test_the_customers_own_words_are_kept_next_to_the_hints() -> None:
    # A product name in a short message must not be lost behind the English hint.
    assert "Corolla" in understood("Corolla ki price?")
    assert understood("nahi shukriya") == "no thanks."


def test_busy_callback_day_and_time_in_roman_urdu() -> None:
    today = date(2026, 12, 29)  # a Tuesday
    c = read_closing(_conversation("main abhi masroof hoon"), today)
    assert c.busy
    c = read_closing(_conversation("kal shaam 5 baje call karna"), today)
    assert c.callback and c.callback_day == today + timedelta(days=1) and c.callback_at == time(17, 0)
    c = read_closing(_conversation("parson sadhe 4 baje test drive ke liye aa jaunga"), today)
    assert c.wanted and c.day == today + timedelta(days=2) and c.at == time(16, 30)


def test_moods_in_roman_urdu() -> None:
    assert mood("yeh kya bakwas hai") is Mood.ANGRY
    assert mood("samajh nahi aaya") is Mood.CONFUSED
    assert mood("jaldi batao") is Mood.HURRIED


def test_the_opening_understands_roman_urdu() -> None:
    texts = OpeningTexts(assistant="John", company="SK Company")
    o = CallOpening(CallerProfile(name="Ali Raza", source="inquiry", topic="cars"), texts)
    step = o.handle("Assalam o Alaikum, ji main hi bol raha hoon")
    assert step is not None and step.step == "intro" and o.name_confirmed
    wrong = CallOpening(CallerProfile(name="Ali Raza", source="inquiry", topic="cars"), texts)
    step = wrong.handle("nahi, yeh ghalat number hai")
    assert step is not None and step.action == "wrong_person"
    busy = CallOpening(CallerProfile(name="Ali Raza", source="inquiry", topic="cars"), texts)
    step = busy.handle("main abhi masroof hoon")
    assert step is not None and step.step == "busy"


# --- John's reply language and fixed words ------------------------------------------------------------


async def _plan(*lines: str, start: Language = Language.ENGLISH, focus: str | None = None) -> Any:
    service = SalesService(store=None, playbook=Playbook(attempts_after_no=1), advisor=None,  # type: ignore[arg-type]
                           default_currency="PKR", start_language=start)
    history = _conversation(*lines[:-1])
    return await service.plan(lines[-1], history, [], focus=focus)


@pytest.mark.anyio
async def test_a_roman_urdu_customer_gets_roman_urdu_rules_and_an_english_one_does_not() -> None:
    urdu = await _plan("Mujhe car chahiye.")
    assert urdu.meta["language"] == "roman_ur" and "Reply only in simple, everyday Roman Urdu" in urdu.guidance
    english = await _plan("I want a car.")
    assert english.meta["language"] == "en" and "Roman Urdu" not in english.guidance


@pytest.mark.anyio
async def test_the_call_language_can_be_set_per_call() -> None:
    p = await _plan("ok", focus="Call language: roman_ur")
    assert p.meta["language"] == "roman_ur"


@pytest.mark.anyio
async def test_person_and_goodbye_are_said_in_the_customers_language() -> None:
    human = await _plan("kisi insaan se baat karwao")
    assert human.reply == HUMAN_REPLY_UR
    assert (await _plan("let me talk to a person")).reply == HUMAN_REPLY
    second = await _plan("mujhe nahi chahiye", "Kya aap koi sasta model dekhna chahenge?", "nahi, mujhe bilkul nahi chahiye")
    assert second.stage is Stage.DECLINED and second.meta.get("end_call") is True
    assert GOODBYE_UR in second.guidance and GOODBYE not in second.guidance


@pytest.mark.anyio
async def test_johns_roman_urdu_questions_count_as_asked() -> None:
    p = await _plan("Mujhe car chahiye", "Bilkul! Aap ka budget kitna hai?", "30 lakh")
    assert p.state.budget is not None and p.state.budget.amount == Decimal(3_000_000)
    assert p.unwanted("Aap ka budget kitna hai?") in ("repeated_question", "repeated_sentence")


# --- John's own Roman Urdu words, checked like English -------------------------------------------------


@pytest.mark.parametrize("sentence", [
    "Maine aap ka test drive book kar diya hai.", "Aap ka appointment confirm ho gaya hai.",
])
def test_a_booking_john_did_not_make_is_caught(sentence: str) -> None:
    assert CLAIMS_BOOKING.search(sentence) or check_sentence(sentence, has_verified_knowledge=True)


def test_actions_and_discounts_john_cannot_promise() -> None:
    assert "action_claim" in check_sentence("Maine aap ka order kar diya hai.", has_verified_knowledge=True)
    assert "discount" in check_sentence("Aap ko discount mil jayega.", has_verified_knowledge=True)
    assert check_sentence("Bilkul! Aap ka budget kitna hai?", has_verified_knowledge=True) == []


@pytest.mark.anyio
async def test_pressure_and_promises_are_left_out_in_roman_urdu() -> None:
    p = await _plan("Mujhe car chahiye.")
    assert p.unwanted("Abhi faisla karein, yeh aakhri mauqa hai.") == "pressure"
    assert p.unwanted("Hum aap ko dobara call nahi karenge.") == "unbacked_promise"


def test_fallback_answers_are_in_roman_urdu_for_a_roman_urdu_call() -> None:
    shaper = ResponseShaper(max_sentences=2, max_chars=300, has_verified_knowledge=True, roman_urdu=True,
                            unwanted=lambda s: "pressure")
    assert shaper.shape("Abhi khareed lein, yeh aakhri mauqa hai.").text == LEFT_OUT_RESPONSE_UR
    empty = ResponseShaper(max_sentences=2, max_chars=300, has_verified_knowledge=True, roman_urdu=True)
    assert empty.shape("   ").text == VERIFICATION_RESPONSE_UR


# --- on the phone: the opening, the call's fixed words ---------------------------------------------

from tests.test_john_sales_calls import ALI, TEXTS, Brain, Store  # noqa: E402
from app.realtime.engine import EngineConfig, VoiceSession  # noqa: E402
from app.telephony import roman_urdu  # noqa: E402
from app.telephony.session import ROMAN_URDU_REPLIES, CallBrain  # noqa: E402


def test_a_call_set_to_roman_urdu_opens_in_it() -> None:
    o = CallOpening(ALI, TEXTS, language=Language.ROMAN_URDU)
    assert o.first_line() == "Assalam o Alaikum! Kya meri baat Ali Raza se ho rahi hai?"
    step = o.handle("ji haan")
    assert step is not None and step.step == "intro"
    assert step.reply == (
        "Assalam o Alaikum Ali, main SK Company se John hoon, AI assistant. Aap ne haal hi mein humse cars ke baare "
        "mein poocha tha. Calls na chahein to bata dijiye. Kya abhi baat ho sakti hai?"
    )
    assert len(step.reply.split()) <= 40 and step.reply.count("?") == 1  # short on the phone, one question
    assert "Aap ne haal hi mein humse cars ke baare mein poocha tha." in step.reply
    assert "Calls na chahein to bata dijiye" in step.reply  # the opt-out notice, in Roman Urdu too


def test_an_english_opening_switches_when_the_customer_answers_in_roman_urdu() -> None:
    o = CallOpening(ALI, TEXTS)
    assert o.first_line().startswith("Hello, am I speaking with")
    step = o.handle("ji main hi bol raha hoon, aap kaun?")
    assert step is not None and step.step == "intro" and step.reply.startswith("Assalam o Alaikum Ali, main SK Company se John hoon, AI assistant.")
    assert o.language is Language.ROMAN_URDU


def test_a_bare_hello_gets_who_we_are_again_not_a_sales_question() -> None:
    o = CallOpening(CallerProfile(source="unknown", topic="cars"), TEXTS)  # no name: starts with the introduction
    step = o.handle("Hello?")
    assert step is not None and step.step == "intro_again"
    assert step.reply == "Sorry if the line was unclear. It's John from SK Company, an AI assistant, calling about cars: is now a good time?"
    assert not set(step.reply.split(". ")) & set(o.first_line().split(". "))  # nothing said twice
    assert o.handle("Hello?") is None or o.state == "done"  # only once


def _call(language: Language = Language.ENGLISH) -> tuple[CallBrain, Store]:
    store = Store()

    async def nothing(*_: Any) -> None:
        return None

    call = CallBrain(Brain(), store, can_transfer=False, on_opt_out=nothing, on_human_unavailable=nothing,  # type: ignore[arg-type]
                     opening=CallOpening(ALI, TEXTS, language=language), language=language)
    return call, store


@pytest.mark.anyio
async def test_do_not_call_in_roman_urdu_is_confirmed_in_roman_urdu_and_ends_the_call() -> None:
    import uuid

    call, _ = _call()
    said = await call.reply("mujhe dobara call mat karna", uuid.uuid4(), lambda: True)
    assert said.text == ROMAN_URDU_REPLIES.opted_out and call.action == "opted_out" and said.language == "roman_ur"


@pytest.mark.anyio
async def test_an_english_call_keeps_english_fixed_words() -> None:
    import uuid

    call, _ = _call()
    said = await call.reply("Stop calling me.", uuid.uuid4(), lambda: True)
    assert said.text.startswith("Understood.") and said.language == "en"


def test_the_voice_engine_says_its_fixed_words_in_the_calls_language() -> None:
    from tests.realtime_fakes import FakeBrain, FakeTranscriber

    cfg = EngineConfig(silence_goodbye_text="Goodbye.", unclear_again_text="Unclear.",
                       texts_by_language={"roman_ur": roman_urdu.ENGINE_TEXTS})
    voice = VoiceSession(config=cfg, detector=None, transcriber=FakeTranscriber([]), brain=FakeBrain(),  # type: ignore[arg-type]
                         speaker=None, events=None)  # type: ignore[arg-type]
    voice.use_language("roman_ur")
    assert voice.config.reprompt_text == roman_urdu.ENGINE_TEXTS["reprompt_text"]
    assert voice.config.silence_goodbye_text.endswith("Khuda hafiz.")
    voice.use_language("en")
    assert voice.config.reprompt_text == cfg.reprompt_text and voice.config.silence_goodbye_text == "Goodbye."


def test_the_call_review_does_not_mark_down_roman_urdu() -> None:
    from app.sales.review import review_call

    messages = [
        Msg("assistant", "Assalam o Alaikum Ali, main John bol raha hoon SK Company se."),
        Msg("user", "ji"),
        Msg("assistant", "Shukriya Ali! Aap ka budget kitna hai?"),
        Msg("user", "30 lakh"),
        Msg("assistant", "Theek hai. Hamare paas Breeze 1.0 hai, 28 lakh ki. Kya aap test drive lena pasand karenge?"),
        Msg("user", "haan"),
        Msg("assistant", "Bohat acha. Aap ke liye kaunsa din behtar hai, Monday ya Tuesday?"),
    ]
    review = review_call(messages, customer_name="Ali Raza", outcome="completed")
    assert review is not None and review.checks["polite"] and review.checks["closing_attempt"]
    assert review.checks["name_use"] and review.score == 100


def test_the_closing_steps_in_roman_urdu() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from app.sales.closing import ClosingConfig, next_step, say_when_ur

    now = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo("Asia/Karachi"))  # Tuesday
    cfg = ClosingConfig(timezone="Asia/Karachi")
    c = read_closing(_conversation("mujhe test drive leni hai"), now.date())
    step = next_step(c, cfg, "Breeze", lambda _: 0, now, visit="test drive", urdu=True)
    assert step is not None and step.step == "ask_day"
    assert step.reply == "Bohat acha. test drive ke liye aap ko kaunsa din behtar lagega, kal ya jumeraat?"
    c = read_closing(_conversation("mujhe test drive leni hai", step.reply, "juma ko", "x", "dopehar 3 baje"), now.date())
    step = next_step(c, cfg, "Breeze", lambda _: 0, now, visit="test drive", urdu=True)
    assert step is not None and step.step == "confirm" and "juma, 1 January dopehar 3 baje" in step.reply
    assert step.reply.endswith("Kya main yeh darkhwast our sales team ko de doon?")
    busy = next_step(read_closing(_conversation("main abhi masroof hoon"), now.date()), cfg, None, lambda _: 0, now, urdu=True)
    assert busy is not None and busy.reply.startswith("Maaf kijiye, aap masroof hain.")
    assert say_when_ur(now.date(), time(17, 0), now.date()) == "aaj shaam 5 baje"


def test_come_and_see_is_a_visit_and_bataiye_is_go_ahead() -> None:
    assert "i'd like to book a visit." in understood("Acha lag raha hai. Kya main dekhne aa sakta hoon?")
    assert understood("Haan ji, bataiye.") == "yes, go ahead."


def test_a_negated_roman_urdu_offer_is_not_an_invented_discount() -> None:
    assert check_sentence("Abhi is par koi discount offer nahi hai.", has_verified_knowledge=True) == []


# --- speech recognised as Hindi script, written as Roman Urdu --------------------------------------


@pytest.mark.parametrize(("devanagari", "roman"), [
    ("मुझे गाड़ी चाहिए", "mujhe gari chahie"),
    ("शुक्रिया", "shukriya"),
    ("आप का बजट कितना है", "aap ka bajat kitna hai"),
    ("मैं समझा", "main samjha"),
    ("क़ीमत ज़्यादा है", "qimat zyada hai"),
    ("हम चार लोग हैं", "ham char log hain"),
])
def test_devanagari_becomes_roman_urdu(devanagari: str, roman: str) -> None:
    from app.stt.roman import to_roman

    assert to_roman(devanagari) == roman


def test_roman_from_devanagari_is_understood_like_typed_roman_urdu() -> None:
    from app.stt.roman import to_roman

    said = to_roman("मुझे दोबारा कॉल मत करना")
    assert intent(said) is Intent.STOP_CALLING
    assert to_roman("Demo Motors Breeze 30 lakh") == "Demo Motors Breeze 30 lakh"  # Latin text is left alone


# --- the voice for Roman Urdu ---------------------------------------------------------------------


def test_roman_urdu_is_written_for_an_urdu_voice_and_english_words_stay_english() -> None:
    from app.tts.urdu_speech import to_speech

    assert to_speech("Is gaari ki qeemat 38 lakh hai.") == "इस गाड़ी की क़ीमत 38 लाख है."
    assert to_speech("Aap ka budget kitna hai?") == "आप का budget कितना है?"
    assert to_speech("Demo Motors Breeze ka test drive") == "Demo Motors Breeze का test drive"
    assert to_speech("Mujhy dobara call mat kijiyega.") == "मुझे दोबारा कॉल मत कीजिएगा."  # a spelling variant
    assert to_speech("koi sasti gaari") == "कोई सस्ती गाड़ी"  # not merged into "sasta"


def test_a_call_in_roman_urdu_is_spoken_by_the_urdu_voice() -> None:
    from app.realtime.adapters import TTSSpeaker

    language = {"now": "en"}
    main, urdu = object(), object()
    speaker = TTSSpeaker(main, voice="aiden", speed=None, available=True, urdu=urdu, urdu_voice="hm_omega",  # type: ignore[arg-type]
                         language_for=lambda: language["now"])
    assert speaker._request("Hello.")[0] is main and speaker.key("Ji.") == "Ji."
    language["now"] = "roman_ur"
    tts, request = speaker._request("Ji, bataiye.")
    assert tts is urdu and request.voice == "hm_omega"
    assert speaker.key("Ji.") == "ur|Ji."  # its recording is kept apart from the English voice's
    assert speaker.key("Ji.", "en") == "Ji."
    no_urdu = TTSSpeaker(main, voice=None, speed=None, available=True, language_for=lambda: "roman_ur")  # type: ignore[arg-type]
    assert no_urdu._request("Ji.")[0] is main  # not installed: the main voice reads it


# --- Azure: Pakistani Urdu voices --------------------------------------------------------------


def test_roman_urdu_is_written_in_urdu_script_for_the_azure_voice() -> None:
    from app.tts.urdu_script import to_urdu_script as u

    assert u("Assalam o Alaikum! Kya abhi baat ho sakti hai?") == "السلام علیکم! کیا ابھی بات ہو سکتی ہے؟"
    assert u("Is gaari ki qeemat 26 lakh 50 hazar rupay hai.") == "اس گاڑی کی قیمت 26 لاکھ 50 ہزار روپے ہے۔"
    assert u("Aap ka budget kitna hai?") == "آپ کا budget کتنا ہے؟"  # English words stay English
    assert u("Demo Motors Breeze ka test drive") == "Demo Motors Breeze کا test drive"
    assert u("Mujhy gari chahye.") == "مجھے گاڑی چاہیے۔"  # spelling variants
    assert u("koi sasti gaari") == "کوئی سستی گاڑی"


def _wav_bytes() -> bytes:
    import io

    import numpy as np
    import soundfile as sf

    buf = io.BytesIO()
    sf.write(buf, np.zeros(2400, dtype="float32"), 24000, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def test_azure_gets_urdu_script_and_the_key_in_its_header_only() -> None:
    import httpx

    from app.tts.providers.azure_provider import AzureUrduProvider
    from app.tts.providers.base import SynthesisOptions

    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=_wav_bytes())

    p = AzureUrduProvider(key="test-key", region="CentralIndia", client=httpx.Client(transport=httpx.MockTransport(answer)))
    voice = p.voices()[0]
    assert voice.provider_voice == "ur-PK-AsadNeural" and voice.language == "ur"
    audio = p.synthesize_sync("Ji, shukriya.", SynthesisOptions(voice, "ur"))
    assert audio.sample_rate == 24000 and len(audio.samples) == 2400
    req = seen[0]
    assert str(req.url) == "https://centralindia.tts.speech.microsoft.com/cognitiveservices/v1"
    assert req.headers["Ocp-Apim-Subscription-Key"] == "test-key"
    body = req.content.decode()
    assert "ur-PK-AsadNeural" in body and "جی، شکریہ۔" in body and "test-key" not in body


def test_azure_errors_are_clear_and_a_missing_key_is_not_set_up() -> None:
    import httpx

    from app.tts.providers.azure_provider import AzureUrduProvider
    from app.tts.providers.base import SynthesisOptions, TTSBusyError, TTSModelNotAvailableError

    def provider(status: int) -> AzureUrduProvider:
        return AzureUrduProvider(key="k", region="eastus", client=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(status))))

    voice = provider(200).voices()[0]
    with pytest.raises(TTSModelNotAvailableError, match="refused the key"):
        provider(401).synthesize_sync("Ji.", SynthesisOptions(voice, "ur"))
    with pytest.raises(TTSBusyError):
        provider(429).synthesize_sync("Ji.", SynthesisOptions(voice, "ur"))
    unset = AzureUrduProvider(key=None, region="")
    assert not unset.available()
    with pytest.raises(TTSModelNotAvailableError, match="AZURE_SPEECH_KEY"):
        unset.synthesize_sync("Ji.", SynthesisOptions(voice, "ur"))


def test_the_urdu_voice_is_azure_with_a_key_else_the_free_edge_voice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings
    from app.tts.providers.edge_provider import EdgeUrduProvider
    from app.tts.providers.kokoro_provider import KokoroUrduProvider
    from app.tts.runtime import create_urdu_tts

    base = get_settings().model_dump()
    installed = {"edge": True, "kokoro": False}
    monkeypatch.setattr(EdgeUrduProvider, "available", lambda self: installed["edge"])
    monkeypatch.setattr(KokoroUrduProvider, "available", lambda self: installed["kokoro"])

    def chosen(**changes: Any) -> str | None:
        tts = create_urdu_tts(Settings(**{**base, "tts_urdu_model_dir": str(tmp_path), **changes}))
        return tts.provider.name if tts else None

    no_key = {"azure_speech_key": None, "azure_speech_region": ""}
    assert chosen(**no_key, tts_urdu_provider="auto") == "edge"  # free, no key
    assert chosen(azure_speech_key="k", azure_speech_region="eastus", tts_urdu_provider="auto") == "azure"
    assert chosen(azure_speech_key="k", azure_speech_region="eastus", tts_urdu_provider="none") is None
    installed["kokoro"] = True
    assert chosen(**no_key, tts_urdu_provider="auto") == "edge+kokoro"  # Kokoro speaks what Edge cannot
    assert chosen(tts_urdu_provider="kokoro") == "kokoro"
    installed.update(edge=False, kokoro=False)
    assert chosen(**no_key, tts_urdu_provider="auto") is None  # nothing set up: the main voice


def test_a_sentence_the_cloud_voice_cannot_make_is_spoken_by_the_backup() -> None:
    from app.tts.providers.base import RawAudio, SynthesisOptions, TTSCancelledError, TTSSynthesisError
    from app.tts.providers.edge_provider import FallbackProvider

    class Fake:
        name = "fake"

        def __init__(self, fail: Exception | None, rate: int) -> None:
            self.fail, self.rate, self.voice_ids = fail, rate, []

        def voices(self) -> list[Any]:
            from app.tts.providers.base import VoiceProfile

            return [VoiceProfile(id=f"v{self.rate}", label="", provider_voice=f"v{self.rate}", language="ur",
                                 accent="unspecified", gender=None, description="")]

        def synthesize_sync(self, text: str, options: SynthesisOptions) -> RawAudio:
            self.voice_ids.append(options.voice.id)
            if self.fail:
                raise self.fail
            return RawAudio(samples=[0.0], sample_rate=self.rate)

    cloud, local = Fake(TTSSynthesisError("down"), 24000), Fake(None, 22050)
    p = FallbackProvider(cloud, local)  # type: ignore[arg-type]
    out = p.synthesize_sync("Ji.", SynthesisOptions(cloud.voices()[0], "ur"))
    assert out.sample_rate == 22050 and local.voice_ids == ["v22050"] and p.fallbacks == 1
    stopped = FallbackProvider(Fake(TTSCancelledError("x"), 1), local)  # type: ignore[arg-type]
    with pytest.raises(TTSCancelledError):  # the caller interrupted: nothing is said
        stopped.synthesize_sync("Ji.", SynthesisOptions(cloud.voices()[0], "ur"))


def test_urdu_script_writes_number_words_and_everyday_words_in_urdu() -> None:
    """A word left in Latin letters is read as English ("pachees" came out garbled)."""
    from app.tts.urdu_script import to_urdu_script

    spoken = to_urdu_script("Is ki qeemat pachees lakh hai, saat log aaram se baith sakte hain, budget ahem hai.")
    assert "پچیس" in spoken and "آرام" in spoken and "بیٹھ" in spoken and "اہم" in spoken
    assert re.findall(r"[A-Za-z]+", spoken) == ["budget"]  # only the English word stays English


def test_a_voice_that_reads_only_urdu_script_gets_english_words_and_numbers_in_urdu() -> None:
    """OmniVoice stumbles over a Latin word inside Urdu ("budget" came out garbled)."""
    from app.tts.urdu_script import to_urdu_script as u

    assert u("Budget ahem hai, 25 lakh aur 30% down payment.", english_in_urdu=True) == (
        "بجٹ اہم ہے، پچیس لاکھ اور تیس فیصد ڈاؤن پیمنٹ۔"
    )
    assert u("Kal 5 baje test drive?", english_in_urdu=True) == "کل پانچ بجے ٹیسٹ ڈرائیو؟"
    assert u("Aap ka budget kitna hai?") == "آپ کا budget کتنا ہے؟"  # the default is unchanged


def test_in_urdu_he_introduces_himself_as_ali_and_keeps_the_name_he_gave() -> None:
    texts = OpeningTexts(assistant="John", company="SK Company", assistant_urdu="Ali")
    urdu = CallOpening(CallerProfile(source="inquiry", topic="cars"), texts, language=Language.ROMAN_URDU)
    assert "main SK Company se Ali hoon" in urdu.first_line() and "John" not in urdu.first_line()
    english = CallOpening(CallerProfile(source="inquiry", topic="cars"), texts)
    assert "this is John" in english.first_line()
    # The name he gave stays: an English intro, then the customer speaks Urdu.
    english.language = Language.ROMAN_URDU
    assert "Main John hoon" in english._who()
    # The model is told the name of this call when it is not the usual one.
    assert any("your name is Ali" in line for line in profile_context(CallerProfile(source="inquiry"), urdu))
    assert not any("your name is" in line for line in profile_context(CallerProfile(source="inquiry"), english))


def test_the_prompt_gives_the_urdu_name() -> None:
    from app.ai.prompts.system_prompts import Persona, _identity

    said = _identity(Persona(assistant_name="John", company_name="SK Company", assistant_name_urdu="Ali"))
    assert said.startswith("You are John, a professional AI sales assistant for SK Company. When you speak Roman Urdu")
    assert "your name is Ali" in said
    assert "Urdu" not in _identity(Persona(assistant_name="John", assistant_name_urdu="John"))


# --- OmniVoice: the local Urdu voice "Ali" ------------------------------------------------------


def test_omnivoice_gets_urdu_script_with_english_words_and_numbers_in_urdu() -> None:
    import httpx

    from app.tts.providers.base import SynthesisOptions
    from app.tts.providers.omnivoice_provider import OmniVoiceUrduProvider

    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=_wav_bytes())

    p = OmniVoiceUrduProvider(url="http://127.0.0.1:8770/", client=httpx.Client(transport=httpx.MockTransport(answer)))
    voice = p.voices()[0]
    assert (voice.id, voice.language, voice.gender) == ("ali", "ur", "male")  # one fixed voice
    audio = p.synthesize_sync("Budget 25 lakh hai.", SynthesisOptions(voice, "ur"))
    assert audio.sample_rate == 24000 and len(audio.samples) == 2400
    assert str(seen[0].url) == "http://127.0.0.1:8770/tts"
    assert json.loads(seen[0].content) == {"text": "بجٹ پچیس لاکھ ہے۔"}


def test_omnivoice_failures_are_tts_errors_so_the_backup_speaks() -> None:
    import httpx

    from app.tts.providers.base import SynthesisOptions, TTSSynthesisError
    from app.tts.providers.omnivoice_provider import OmniVoiceUrduProvider

    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    for transport in (httpx.MockTransport(down), httpx.MockTransport(lambda r: httpx.Response(500))):
        p = OmniVoiceUrduProvider(url="http://127.0.0.1:8770", client=httpx.Client(transport=transport))
        with pytest.raises(TTSSynthesisError):
            p.synthesize_sync("Ji.", SynthesisOptions(p.voices()[0], "ur"))
    assert not OmniVoiceUrduProvider(url="http://127.0.0.1:8770", client=httpx.Client(transport=httpx.MockTransport(down))).available()


def test_the_omnivoice_choice_uses_omnivoice_with_kokoro_behind_it_and_not_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import Settings
    from app.tts.providers.kokoro_provider import KokoroUrduProvider
    from app.tts.runtime import create_urdu_tts

    base = get_settings().model_dump()
    installed = {"kokoro": True}
    monkeypatch.setattr(KokoroUrduProvider, "available", lambda self: installed["kokoro"])

    def chosen() -> str | None:
        tts = create_urdu_tts(Settings(**{**base, "tts_urdu_model_dir": str(tmp_path), "tts_urdu_provider": "omnivoice"}))
        return tts.provider.name if tts else None

    assert chosen() == "omnivoice+kokoro"
    installed["kokoro"] = False
    assert chosen() == "omnivoice"


def test_pakistani_names_are_written_in_urdu_so_the_voice_says_them_right() -> None:
    """"Ali" in Latin letters came out wrong on the OmniVoice voice."""
    from app.tts.urdu_script import to_urdu_script as u

    assert u("main SK Company se Ali hoon", english_in_urdu=True) == "میں ایس کے کمپنی سے علی ہوں"
    assert u("Kya meri baat Ali Raza se ho rahi hai?") == "کیا میری بات علی رضا سے ہو رہی ہے؟"
    assert u("Fatima, Lahore", english_in_urdu=True) == "فاطمہ، لاہور"


def test_om_signs_whisper_writes_over_noise_are_no_words() -> None:
    """A crackling Bluetooth line came back as "ॐ ॐ ॐ ॐ ॐ ॐ" and John answered it."""
    import asyncio
    from types import SimpleNamespace

    import numpy as np

    from app.realtime.adapters import STTTranscriber
    from app.stt.roman import to_roman

    assert to_roman("ॐ ॐ ॐ").strip() == ""

    class FakeSTT:
        settings = SimpleNamespace(stt_unclear_logprob=-1.0, stt_capture_path=None, stt_capture_retention_days=1)

        def __init__(self, text: str) -> None:
            self.text = text

        async def transcribe_samples(self, samples: Any, language: str | None = None) -> Any:
            return SimpleNamespace(text=self.text, no_speech=False, language="hi", has_low_confidence=True, segments=[])

    for heard in ("ॐ ॐ ॐ ॐ ॐ ॐ", "...", " । "):
        said = asyncio.run(STTTranscriber(FakeSTT(heard)).transcribe(np.zeros(160, dtype="float32")))  # type: ignore[arg-type]
        assert said.text == "", heard
    kept = asyncio.run(STTTranscriber(FakeSTT("मुझे गाड़ी चाहिए")).transcribe(np.zeros(160, dtype="float32")))  # type: ignore[arg-type]
    assert kept.text.lower().startswith("mujhe")


def test_a_lone_hindi_vowel_sign_glued_to_a_latin_word_becomes_its_sound() -> None:
    from app.stt.roman import to_roman

    assert to_roman("ton kya sel ka jiोn?") == "ton kya sel ka jion?"
