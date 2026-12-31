"""Closing: from "yes, a test drive" (or a demo, a viewing, a trial class) to a booking that really exists.

Steps: the customer wants a visit (test drive) -> which day -> which time -> the time is
checked against the configured opening hours and the bookings already made -> the details
are read back -> the customer confirms -> the booking is saved -> only then is it called
booked. Without configured hours nothing is promised: the request is passed to the team,
who confirm the time themselves. A callback request is saved the same way.

Everything is read from the stored messages, like the rest of the sales state, so a
withdrawn or interrupted turn leaves nothing wrong behind. The replies at each step are
fixed sentences: the model never decides that something was booked."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.core.hours import parse_weekly_hours
from app.sales import signals
from app.sales.language import understood

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

# Visits for any product: test drive, demo, viewing, trial class, consultation, store visit.
_VISIT_WORDS = r"(?:test ?drive|visit|appointment|demo(?:nstration)?|viewing|trial(?: class| lesson)?|consultation)"
_WANTS_VISIT = re.compile(
    rf"\b(?:book|arrange|schedule|set up|take|have|do|want|like|go for|get)\b[^.?!]{{0,25}}\b{_VISIT_WORDS}\b"
    rf"|\b{_VISIT_WORDS}\b[^.?!]{{0,15}}\b(?:please|would be (?:good|great|nice))\b"
    r"|\b(?:come|visit)\b[^.?!]{0,20}\b(?:showroom|store|shop|office|site|see (?:it|the \w+)|try it)\b",
    re.IGNORECASE,
)
_NO_VISIT = re.compile(rf"\b(?:no|not|don't|do not|never)\b[^.?!]{{0,20}}\b(?:{_VISIT_WORDS[3:-1]}|come)\b", re.IGNORECASE)
_CALLBACK = re.compile(
    r"\b(?:call|ring|phone)\s+(?:me\s+)?(?:back|later|again|tomorrow|on\s+\w+day|at\s+\d|in the (?:morning|afternoon|evening))"
    r"|\bcall ?back\b",
    re.IGNORECASE,
)
_NOT_NOW = re.compile(r"\b(?:don't|do not|never|stop)\b[^.?!]{0,10}\bcall", re.IGNORECASE)
_OFFER = re.compile(
    rf"\b(?:book|arrange|schedule|set up|like|want)\b[^.?!]{{0,30}}\b{_VISIT_WORDS}\b[^?]*\?"
    r"|\bvisit (?:our|the) (?:showroom|store|shop|office)\b[^?]*\?",
    re.IGNORECASE,
)
# "I'm busy", "in a meeting", "not a good time": asked for a better time, never sold to.
BUSY = re.compile(
    r"\b(?:i'?m busy|i am busy|busy right now|busy at the moment|in a meeting|i'?m driving|i am driving|at work right now|"
    r"can'?t talk|cannot talk|not a good time|bad time|not now|call (?:me )?(?:back |again )?later|another time|"
    r"some other time|later please)\b",
    re.IGNORECASE,
)
_VAGUE = re.compile(r"\b(morning|afternoon|evening|night|noon|lunch ?time)\b", re.IGNORECASE)


# --- understanding days and times ----------------------------------------------------------


def parse_day(text: str, today: date) -> date | None:
    t = text.lower()
    if re.search(r"\bday after tomorrow\b", t):
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b", t):
        return today + timedelta(days=1)
    if re.search(r"\btoday\b", t):
        return today
    for i, name in enumerate(_DAYS):
        if re.search(rf"\b{name}\b", t):
            ahead = (i - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+({_MONTH})\b", t) or re.search(
        rf"\b({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", t
    )
    if m:
        a, b = m.groups()
        day_s, month_s = (a, b) if a.isdigit() else (b, a)
        month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(month_s[:3]))
        for year in (today.year, today.year + 1):
            try:
                d = date(year, month, int(day_s))
            except ValueError:
                return None
            if d >= today:
                return d
        return None
    m = re.search(r"\b(?:on\s+the\s+|the\s+)(\d{1,2})(?:st|nd|rd|th)\b", t)
    if m:
        day = int(m.group(1))
        for months in range(0, 2):
            y, mo = divmod(today.month - 1 + months, 12)
            try:
                d = date(today.year + y, mo + 1, day)
            except ValueError:
                continue
            if d >= today:
                return d
    return None


def parse_time(text: str) -> time | str | None:
    """A clock time, "vague" for "in the morning", or None."""
    t = text.lower().replace(".", "")
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if not 1 <= hour <= 12 or minute > 59:
            return None
        hour = hour % 12 + (12 if m.group(3) == "pm" else 0)
        return time(hour, minute)
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
    if m:
        return time(int(m.group(1)), int(m.group(2)))
    if re.search(r"\bnoon\b|\bmidday\b", t):
        return time(12, 0)
    m = re.search(r"\b(?:at|around|about)\s+(\d{1,2})(?:\s*o'?clock)?\b(?!\s*(?:st|nd|rd|th|days?|people|lakh))", t) or re.search(
        r"\b(\d{1,2})\s*o'?clock\b", t
    )
    if m:
        hour = int(m.group(1))
        if 1 <= hour <= 12:
            # Business hours: "at 3" is the afternoon, "at 10" the morning.
            return time(hour + 12 if hour <= 7 else hour, 0)
    if _VAGUE.search(t):
        return "vague"
    return None


def say_when(day: date, at: time | None, today: date) -> str:
    when = "today" if day == today else "tomorrow" if day == today + timedelta(days=1) else f"{_DAYS[day.weekday()].capitalize()}, {day.day} {_MONTHS[day.month - 1].capitalize()}"
    if at is None:
        return when
    hour = at.hour % 12 or 12
    clock = f"{hour}:{at.minute:02d}" if at.minute else f"{hour}"
    return f"{when} at {clock} {'pm' if at.hour >= 12 else 'am'}"


_DAYS_UR = ("peer", "mangal", "budh", "jumeraat", "juma", "hafta", "itwaar")


def say_when_ur(day: date, at: time | None, today: date) -> str:
    """As `say_when`, in Roman Urdu: "kal shaam 5 baje", "juma, 1 January dopehar 3 baje"."""
    when = "aaj" if day == today else "kal" if day == today + timedelta(days=1) else f"{_DAYS_UR[day.weekday()]}, {day.day} {_MONTHS[day.month - 1].capitalize()}"
    if at is None:
        return when
    hour = at.hour % 12 or 12
    clock = f"{hour}:{at.minute:02d}" if at.minute else f"{hour}"
    period = "subah" if at.hour < 12 else "dopehar" if at.hour < 16 else "shaam" if at.hour < 19 else "raat"
    return f"{when} {period} {clock} baje"


# --- what the conversation says about the closing ------------------------------------------


@dataclass
class Closing:
    offered: bool = False
    wanted: bool = False
    visit_declined: bool = False
    day: date | None = None
    at: time | None = None
    vague_time: bool = False
    last_step: str | None = None  # the closing step the AI's latest reply was
    confirmed: bool = False
    rejected_summary: bool = False
    booked: dict[str, Any] | None = None  # from the database
    callback: bool = False
    callback_day: date | None = None
    callback_at: time | None = None
    callback_saved: bool = False
    busy: bool = False  # their latest words: busy now, and no time for a call back given yet
    asked_callback: bool = False  # our latest reply asked when to call back
    meta: dict[str, Any] = field(default_factory=dict)


def _closing_meta(message: Any) -> dict[str, Any]:
    meta = getattr(message, "meta", None) or {}
    return dict((meta.get("sales") or {}).get("closing") or {})


def read_closing(messages: list[Any], today: date) -> Closing:
    c = Closing()
    for m in messages:
        role = str(getattr(getattr(m, "role", ""), "value", getattr(m, "role", "")))
        text = understood(m.content or "") if role == "user" else signals.clean(m.content or "")
        if role == "assistant":
            step = _closing_meta(m)
            c.last_step = step.get("step")
            opening = (getattr(m, "meta", None) or {}).get("opening")
            c.asked_callback = c.last_step == "callback_when" or opening == "busy"
            if c.last_step == "callback_saved":
                c.callback_saved = True
            if not c.last_step and _OFFER.search(text):
                c.last_step = "offer"
                c.offered = True
            continue
        if role != "user":
            continue
        asked = c.last_step
        day_said, time_said = parse_day(text, today), parse_time(text)
        if (_CALLBACK.search(text) and not _NOT_NOW.search(text)) or (
            c.asked_callback and (day_said is not None or time_said is not None) and not c.wanted
        ):
            c.callback = True
            c.callback_saved = False
        c.busy = bool(BUSY.search(text)) and not c.callback
        if c.callback and not c.callback_saved:
            c.callback_day = parse_day(text, today) or c.callback_day
            got = parse_time(text)
            c.callback_at = got if isinstance(got, time) else c.callback_at
        if _NO_VISIT.search(text) or (asked == "offer" and (signals.short_no(text) or signals.declines(text))):
            c.wanted, c.visit_declined = False, True
            continue
        if _WANTS_VISIT.search(text) or (asked == "offer" and signals.says_yes(text)):
            c.wanted, c.visit_declined = True, False
        if not c.wanted:
            continue
        if asked == "confirm":
            if signals.says_yes(text):
                c.confirmed = True
                continue
            if signals.short_no(text) or signals.declines(text):
                c.rejected_summary, c.day, c.at, c.confirmed = True, None, None, False
        day, at = parse_day(text, today), parse_time(text)
        if day is not None:
            c.day, c.confirmed = day, False
        if isinstance(at, time):
            c.at, c.vague_time, c.confirmed = at, False, False
        elif at == "vague" and c.at is None:
            c.vague_time = True
    return c


# --- the next closing step -----------------------------------------------------------------


@dataclass(frozen=True)
class ClosingConfig:
    label: str = ""  # fixed name for every visit; empty: the product's sales strategy names it
    hours: str = ""  # weekly opening hours; empty = unknown, so nothing is promised
    slots_per_hour: int = 2
    timezone: str = "Asia/Karachi"

    def now(self) -> datetime:
        return datetime.now(ZoneInfo(self.timezone))


@dataclass
class Step:
    step: str
    reply: str
    book: dict[str, Any] | None = None  # what to save before the reply may be said


def _open_at(cfg: ClosingConfig, day: date, at: time) -> bool:
    rules = parse_weekly_hours(cfg.hours)
    return any(d == day.weekday() and a <= at < b for d, a, b in rules)


def describe_hours(cfg: ClosingConfig) -> str:
    """'Monday to Saturday, 10 am to 6 pm' style, from the configured hours."""
    return ", ".join(p.strip() for p in cfg.hours.split(",") if p.strip())


def next_step(
    c: Closing, cfg: ClosingConfig, product: str | None, taken: Any, now: datetime | None = None,
    *, visit: str | None = None, team: str = "our sales team", urdu: bool = False,
) -> Step | None:
    """`taken(start: datetime) -> int`: visits already booked in the hour starting then.
    `visit`: what this product's visit is called (test drive, demo); None: callbacks only."""
    now = now or cfg.now()
    today = now.date()
    label = cfg.label or visit
    of = "for" if label and any(w in label for w in ("class", "lesson", "consultation", "call")) else "of"
    what = (f"{label} {of} the {product}" if product else label) or ""
    if urdu:
        return _next_step_ur(c, cfg, product, taken, now, label=label, team=team)

    if c.busy and not c.booked:
        return Step("callback_when", "I'm sorry to catch you at a busy time. When would be a better time for us to call you back?")
    if c.callback and not c.callback_saved and not c.booked:
        if c.callback_day is None and c.callback_at is None:
            return Step("callback_when", "Of course. When would be a good time for a colleague to call you back?")
        day = c.callback_day or today
        when = say_when(day, c.callback_at, today)
        starts = datetime.combine(day, c.callback_at or time(10, 0), now.tzinfo) if c.callback_at or c.callback_day else None
        return Step(
            "callback_saved",
            f"Thank you. I've passed your request for a call back {when} to the team. "
            "Is there anything else I can help you with?",
            book={"kind": "callback", "status": "requested", "starts_at": starts, "when_text": when},
        )

    if not label or c.booked or not c.wanted or c.visit_declined:
        return None
    hours = describe_hours(cfg)
    if c.day is None:
        tail = f" We're open {hours}." if hours else ""
        again = "No problem. " if c.rejected_summary else "Great. "
        first, second = two_days(cfg, today)
        return Step("ask_day", f"{again}Which day suits you better for the {label}, {first} or {second}?{tail}")
    if c.at is None:
        lead = "Which exact time" if c.vague_time else "What time"
        return Step("ask_time", f"{lead} on {say_when(c.day, None, today)} would suit you?")
    starts = datetime.combine(c.day, c.at, now.tzinfo)
    when = say_when(c.day, c.at, today)
    if starts <= now + timedelta(minutes=30):
        return Step("ask_day", "That time has already passed or is too soon. Which other day and time would suit you?")
    if hours:
        if not _open_at(cfg, c.day, c.at):
            return Step("ask_time", f"Sorry, {team} is available {hours}. Which time within those hours would suit you?")
        if taken(starts) >= cfg.slots_per_hour:
            free = _next_free(cfg, starts, taken)
            offer = f" Would {say_when(free.date(), free.time(), today)} work instead?" if free else " Which other day would suit you?"
            return Step("ask_time", f"I'm sorry, {when} is already fully booked.{offer}")
    if not c.confirmed:
        ask = "Shall I book it?" if hours else f"Shall I pass this request to {team}?"
        return Step("confirm", f"So that's a {what} {when}. {ask}", book=None)
    status = "booked" if hours else "requested"
    if status == "booked":
        reply = f"Done. Your {what} is booked for {when}. Our team will be expecting you. Is there anything else I can help you with?"
    else:
        reply = (f"Thank you. I've passed your request for a {what} {when} to {team}, "
                 "and they will call you to confirm the time. Is there anything else I can help you with?")
    return Step(status, reply, book={"kind": "visit", "label": label, "status": status, "starts_at": starts, "when_text": when})


def _next_step_ur(
    c: Closing, cfg: ClosingConfig, product: str | None, taken: Any, now: datetime, *, label: str | None, team: str,
) -> Step | None:
    """`next_step` for a customer who speaks Roman Urdu: the same steps, the same checks."""
    today = now.date()
    what = (f"{product} ka {label}" if product else label) or ""
    help_more = "Kya main aap ki kisi aur cheez mein madad kar sakta hoon?"
    if c.busy and not c.booked:
        return Step("callback_when", "Maaf kijiye, aap masroof hain. Hum aap ko kis waqt dobara call karein?")
    if c.callback and not c.callback_saved and not c.booked:
        if c.callback_day is None and c.callback_at is None:
            return Step("callback_when", "Ji zaroor. Hamara colleague aap ko kis waqt call kare?")
        day = c.callback_day or today
        when = say_when_ur(day, c.callback_at, today)
        starts = datetime.combine(day, c.callback_at or time(10, 0), now.tzinfo) if c.callback_at or c.callback_day else None
        return Step(
            "callback_saved", f"Shukriya. Maine {when} call back ki darkhwast team ko de di hai. {help_more}",
            book={"kind": "callback", "status": "requested", "starts_at": starts, "when_text": say_when(day, c.callback_at, today)},
        )
    if not label or c.booked or not c.wanted or c.visit_declined:
        return None
    hours = describe_hours(cfg)
    if c.day is None:
        tail = f" Hum {hours} available hain." if hours else ""
        again = "Koi baat nahi. " if c.rejected_summary else "Bohat acha. "
        first, second = (_ur_day(d) for d in two_days(cfg, today))
        return Step("ask_day", f"{again}{label} ke liye aap ko kaunsa din behtar lagega, {first} ya {second}?{tail}")
    if c.at is None:
        lead = "exact kitne baje" if c.vague_time else "kis waqt"
        return Step("ask_time", f"{say_when_ur(c.day, None, today)} {lead} aap ke liye theek rahega?")
    starts = datetime.combine(c.day, c.at, now.tzinfo)
    when = say_when_ur(c.day, c.at, today)
    if starts <= now + timedelta(minutes=30):
        return Step("ask_day", "Yeh waqt guzar chuka hai ya bohat qareeb hai. Koi aur din aur waqt bata dein?")
    if hours:
        if not _open_at(cfg, c.day, c.at):
            return Step("ask_time", f"Maaf kijiye, {team} {hours} available hoti hai. In auqaat mein kaunsa waqt theek rahega?")
        if taken(starts) >= cfg.slots_per_hour:
            free = _next_free(cfg, starts, taken)
            offer = f" Kya {say_when_ur(free.date(), free.time(), today)} chal jayega?" if free else " Koi aur din bata dein?"
            return Step("ask_time", f"Maaf kijiye, {when} ka waqt poora book hai.{offer}")
    if not c.confirmed:
        ask = "Kya main book kar doon?" if hours else f"Kya main yeh darkhwast {team} ko de doon?"
        return Step("confirm", f"To yeh {what} {when} ke liye hai. {ask}", book=None)
    status = "booked" if hours else "requested"
    if status == "booked":
        reply = f"Ho gaya. Aap ka {what} {when} ke liye book hai. Hamari team aap ka intezar karegi. {help_more}"
    else:
        reply = (f"Shukriya. Maine {when} {what} ki darkhwast {team} ko de di hai, woh waqt confirm karne ke liye "
                 f"aap ko call karenge. {help_more}")
    return Step(status, reply, book={"kind": "visit", "label": label, "status": status, "starts_at": starts,
                                     "when_text": say_when(c.day, c.at, today)})


def _ur_day(day: str) -> str:
    """A day from `two_days` ("tomorrow", "Monday") in Roman Urdu."""
    if day == "tomorrow":
        return "kal"
    if day == "the day after":
        return "parson"
    return _DAYS_UR[_DAYS.index(day.lower())] if day.lower() in _DAYS else day


def two_days(cfg: ClosingConfig, today: date) -> tuple[str, str]:
    """The next two days the team works (from tomorrow), as spoken: a choice of two is easier
    to answer than "which day?". Without opening hours, any day but Sunday."""
    rules = parse_weekly_hours(cfg.hours) if cfg.hours else []
    days: list[str] = []
    for ahead in range(1, 15):
        d = today + timedelta(days=ahead)
        if (any(w == d.weekday() for w, _, _ in rules) if rules else d.weekday() != 6):
            days.append("tomorrow" if ahead == 1 else _DAYS[d.weekday()].capitalize())
        if len(days) == 2:
            return days[0], days[1]
    return "tomorrow", "the day after"


def _next_free(cfg: ClosingConfig, start: datetime, taken: Any) -> datetime | None:
    probe = start
    for _ in range(24 * 7):
        probe += timedelta(hours=1)
        if _open_at(cfg, probe.date(), probe.time()) and taken(probe) < cfg.slots_per_hour:
            return probe
    return None


FAILED = ("I'm sorry, I couldn't save that just now. I've noted your request, and a colleague will call you back "
          "to arrange it. Is there anything else I can help you with?")
FAILED_UR = ("Maaf kijiye, main abhi yeh save nahi kar saka. Maine aap ki darkhwast note kar li hai, hamara colleague "
             "aap ko call karke time tay kar lega. Kya main aap ki kisi aur cheez mein madad kar sakta hoon?")

# A sentence of the model's own that claims a booking or a callback was arranged.
CLAIMS_BOOKING = re.compile(
    r"\b(?:i'?ve|i have|we'?ve|we have|it'?s|it is|is|has been|have been|all)\s+(?:now\s+)?(?:booked|scheduled|confirmed|reserved|arranged|set up)\b"
    r"|\byour (?:test ?drive|appointment|visit|call ?back) (?:is|has been) (?:booked|scheduled|confirmed|set)\b"
    # Roman Urdu: "maine book kar diya hai", "aap ka test drive confirm ho gaya".
    r"|\b(?:book|schedule|confirm|reserve|arrange|set|pakka)\s+(?:kar\s+(?:di|diya|dia|diye|li|liya|chuka|chuki)|ho\s+(?:gaya|gayi|gai|chuka|chuki))\b",
    re.IGNORECASE,
)
