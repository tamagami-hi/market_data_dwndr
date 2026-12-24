"""The operator's hours: nothing is asked from 09:00 to 16:00 on a trading day.

The job stops a little before nine. A day's candles are asked once the day is over: at
16:00 for NSE and BSE (their last minute is 15:44), near midnight for MCX.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.candles_dhan.ist import DAY, IST

QUIET_FROM = time(8, 55)
OPENS = time(16, 0)
# MCX closes at 23:30, and at 23:55 while the United States are on winter time.
MCX_OVER = time(23, 56)
TOKEN_AT = time(8, 31, 37)
SATURDAY = 5


@dataclass(frozen=True)
class Sessions:
    holidays: frozenset[date] = frozenset()

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < SATURDAY and day not in self.holidays

    def is_quiet(self, now: datetime) -> bool:
        return self.is_trading_day(now.date()) and QUIET_FROM <= now.time() < OPENS

    def may_ask_from(self, now: datetime) -> datetime:
        return datetime.combine(now.date(), OPENS, IST) if self.is_quiet(now) else now

    def last_closed(self, now: datetime) -> date:
        """The last trading day of NSE and BSE that is over."""
        day = now.date() if now.time() >= OPENS else now.date() - DAY
        while not self.is_trading_day(day):
            day -= DAY
        return day

    def sessions_back(self, now: datetime, count: int) -> date:
        """The trading day ``count`` sessions before the last closed one."""
        day = self.last_closed(now)
        for _ in range(count):
            day -= DAY
            while not self.is_trading_day(day):
                day -= DAY
        return day

    def last_mcx_closed(self, now: datetime) -> date:
        """The last weekday MCX is done with. It trades on some of NSE's holidays."""
        day = now.date() if now.time() >= MCX_OVER else now.date() - DAY
        while day.weekday() >= SATURDAY:
            day -= DAY
        return day

    def is_before_a_break(self, session: date) -> bool:
        """Whether no trading day follows at once, so there is time to finish the week."""
        return not self.is_trading_day(session + timedelta(days=1))
