"""Weekly opening hours written as "Mon-Fri 09:00-18:00, Sat 10:00-14:00"."""

from __future__ import annotations

import re
from datetime import datetime, time

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_RULE = re.compile(r"^([a-z]{3})(?:-([a-z]{3}))?\s+(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$")

Rule = tuple[int, time, time]  # weekday, opens, closes


def parse_weekly_hours(value: str) -> list[Rule]:
    rules: list[Rule] = []
    for part in filter(None, (p.strip().lower() for p in value.split(","))):
        m = _RULE.match(part)
        if not m or m[1] not in _DAYS or (m[2] and m[2] not in _DAYS):
            raise ValueError(f'"{part}" is not valid; write e.g. Mon-Fri 09:00-18:00, Sat 10:00-14:00')
        try:
            opens = time(int(m[3]), int(m[4]))
            # 24:00 = until the end of the day
            closes = time.max if (m[5], m[6]) == ("24", "00") else time(int(m[5]), int(m[6]))
        except ValueError:
            raise ValueError(f'"{part}" has an invalid time') from None
        if opens >= closes:
            raise ValueError(f'"{part}" must end later than it starts (split hours that cross midnight)')
        first, last = _DAYS.index(m[1]), _DAYS.index(m[2] or m[1])
        day = first
        while True:
            rules.append((day, opens, closes))
            if day == last:
                break
            day = (day + 1) % 7
    return rules


def is_open(value: str, now: datetime) -> bool:
    """`now` must already be in the local time zone. No rules = always open."""
    rules = parse_weekly_hours(value)
    return not rules or any(d == now.weekday() and a <= now.time() < b for d, a, b in rules)
