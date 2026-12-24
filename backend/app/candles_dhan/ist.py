"""Indian time: a candle's day, and a day's first and last second."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")
DAY = timedelta(days=1)
DAY_SECONDS = 86_400
OFFSET_SECONDS = 19_800
MINUTE = 60


def day_start(day: date) -> int:
    return at(day, time(0, 0))


def at(day: date, moment: time) -> int:
    return int(datetime.combine(day, moment, IST).timestamp())


def ist_day(epoch: float) -> date:
    return datetime.fromtimestamp(epoch, IST).date()


def ist_time(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, IST)


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]
