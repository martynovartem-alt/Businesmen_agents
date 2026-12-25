"""Days named in words are resolved by code, not by the model.

In the first month of real use the assistant put «сегодня» and «завтра» on the wrong date three
times, twice just after midnight. A model works out "tomorrow" from whatever date it believes it
is, and in a long chat that belief goes stale. So the tools take the word itself («завтра»,
«в пятницу», «через 3 дня») and resolve it against the clock of the server.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from ..sheets import parse_date

WEEKDAYS = {"понедельник": 0, "пн": 0, "monday": 0, "mon": 0, "вторник": 1, "вт": 1, "tuesday": 1, "tue": 1,
            "среда": 2, "среду": 2, "ср": 2, "wednesday": 2, "wed": 2, "четверг": 3, "чт": 3, "thursday": 3, "thu": 3,
            "пятница": 4, "пятницу": 4, "пт": 4, "friday": 4, "fri": 4, "суббота": 5, "субботу": 5, "сб": 5,
            "saturday": 5, "sat": 5, "воскресенье": 6, "вс": 6, "sunday": 6, "sun": 6}
SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
WORDS = {"сегодня": 0, "today": 0, "завтра": 1, "tomorrow": 1, "послезавтра": 2}


def resolve_day(value, today: date) -> date | None:
    """A date, or a day in words, as a date. None for an empty value; ValueError for one that cannot be read."""
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return parse_date(value)
    s = re.sub(r"\s+", " ", str(value).strip().lower().replace("ё", "е"))
    s = re.sub(r"^(в|во|на|к|до)\s+", "", s)
    if s in WORDS:
        return today + timedelta(days=WORDS[s])
    if s in WEEKDAYS:                       # the next such day, never today itself
        ahead = (WEEKDAYS[s] - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    m = re.fullmatch(r"\+(\d{1,3})", s) or re.fullmatch(r"через (\d{1,3}) (?:день|дня|дней)", s)
    if m:
        return today + timedelta(days=int(m.group(1)))
    if s in ("через неделю", "+неделя"):
        return today + timedelta(days=7)
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.?", s)          # «23.12»: this year, or the next if it is long past
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        try:
            d = date(today.year, month, day)
            return d if d >= today - timedelta(days=60) else date(today.year + 1, month, day)
        except ValueError:
            raise ValueError(f"cannot read date {value!r}") from None
    d = parse_date(str(value).strip())
    if d is None:
        raise ValueError(f"cannot read date {value!r}; use YYYY-MM-DD or a word such as «завтра», «пятница», «+3»")
    return d


def describe(day: date | None, today: date) -> str:
    """How to say the day to the owner: «сегодня, сб 05.12», «завтра, вс 06.12», «пн 14.12»."""
    if day is None:
        return "без срока"
    label = f"{SHORT[day.weekday()]} {day:%d.%m}"
    word = {0: "сегодня", 1: "завтра", 2: "послезавтра", -1: "вчера"}.get((day - today).days)
    return f"{word}, {label}" if word else label + (f".{day:%Y}" if day.year != today.year else "")


def month_day(year: int, month: int, day: int) -> date:
    """The day of a month, or its last day when the month is shorter («31-го» in February)."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))
