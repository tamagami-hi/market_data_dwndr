"""The operator's hours. Every day the token comes at 08:31:37. On a trading day the job then
asks until 09:00, pauses until 16:00, and goes on until 06:00 of the next trading day. A day
without a market rests from 07:30 alone, until the token: that is when the operator logs in.

The job stops a minute before nine: a request may take 45 seconds, and none is to be on its
way by then. A day's
candles are asked once the day is over: at 16:00 for NSE and BSE (their last minute is
15:44), near midnight for MCX.

Which days those are comes from the settings, and from what the operator enters on the
dashboard while the job runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum

from app.candles_dhan.ist import DAY, IST
from app.ops.market_overrides import EMPTY, MarketOverrides, MarketOverrideStore

# What the operator calls nine o'clock, and when the door shuts for it.
PAUSES_AT = time(9, 0)
QUIET_FROM = time(8, 59)
OPENS = time(16, 0)
# The night's download ends here, and goes on with the token of the new day.
NIGHT_ENDS = time(6, 0)
# On a day without a market it ends for the operator's login, which is between 07:45 and 08:15
# every day. The quarter of an hour after that is for a login that needs a second look.
FREE_NIGHT_ENDS = time(7, 30)
# MCX closes at 23:30, and at 23:55 while the United States are on winter time.
MCX_OVER = time(23, 56)
TOKEN_AT = time(8, 31, 37)
SATURDAY = 5
# A special session has hours of its own; an ordinary day keeps these distances from them.
BEFORE_A_SESSION, AFTER_A_SESSION = timedelta(minutes=20), timedelta(minutes=30)


class Pause(StrEnum):
    """Why nothing is asked now."""

    MARKET = "market"
    MORNING = "morning"

    @property
    def words(self) -> str:
        """Why a run ended for it."""
        is_market = self is Pause.MARKET
        return "the market's hours begin" if is_market else "the night's download is over"


class ClosedHours(Exception):
    """Nothing is sent to Dhan before ``until``."""

    def __init__(self, pause: Pause, until: datetime) -> None:
        when = "in the market's hours" if pause is Pause.MARKET else "in the early morning"
        super().__init__(f"nothing is asked {when}, before {until:%H:%M}")
        self.pause = pause
        self.until = until


@dataclass(frozen=True)
class Sessions:
    holidays: frozenset[date] = frozenset()
    # Weekends and holidays on which the exchange trades all the same.
    special: frozenset[date] = frozenset()
    # The days entered on the dashboard, read again whenever they change.
    dashboard: MarketOverrideStore | None = field(default=None, compare=False)

    def entered(self) -> MarketOverrides:
        return self.dashboard.load() if self.dashboard is not None else EMPTY

    def is_special(self, day: date) -> bool:
        return day in self.special or self.entered().special_for(day.isoformat()) is not None

    def is_trading_day(self, day: date) -> bool:
        """A special session opens a day that is a holiday too, as in the live capture."""
        if self.is_special(day):
            return True
        is_holiday = day in self.holidays or day.isoformat() in self.entered().holiday_dates()
        return day.weekday() < SATURDAY and not is_holiday

    def is_mcx_day(self, day: date) -> bool:
        """MCX trades on some of NSE's holidays, so only a weekend counts as none."""
        return self.is_special(day) or day.weekday() < SATURDAY

    def quiet_hours(self, day: date) -> tuple[time, time]:
        """From when to when nothing is asked if ``day`` is a trading day. The second is also
        when NSE and BSE are over. A special session makes them longer, never shorter."""
        session = self.entered().special_for(day.isoformat())
        if session is None:
            return QUIET_FROM, OPENS
        first = datetime.combine(day, session.open_time) - BEFORE_A_SESSION
        last = datetime.combine(day, session.close_time) + AFTER_A_SESSION
        return (
            min(QUIET_FROM, first.time() if first.date() == day else time.min),
            min(max(OPENS, last.time()), MCX_OVER) if last.date() == day else MCX_OVER,
        )

    def pause(self, now: datetime) -> Pause | None:
        """Whether the job rests now, and why."""
        day, clock = now.date(), now.time()
        if self.is_trading_day(day):
            first, last = self.quiet_hours(day)
            if first <= clock < last:
                return Pause.MARKET
        return Pause.MORNING if self.night_ends(day) <= clock < TOKEN_AT else None

    def night_ends(self, day: date) -> time:
        """When the night's download ends on the morning of ``day``."""
        return NIGHT_ENDS if self.is_trading_day(day) else FREE_NIGHT_ENDS

    def is_quiet(self, now: datetime) -> bool:
        return self.pause(now) is not None

    def check_open(self, now: datetime) -> None:
        """The door in front of every request to Dhan."""
        pause = self.pause(now)
        if pause is not None:
            raise ClosedHours(pause, self.may_ask_from(now))

    def may_ask_from(self, now: datetime) -> datetime:
        """The end of the pause, and of another one that follows at once."""
        while (pause := self.pause(now)) is not None:
            over = self.quiet_hours(now.date())[1] if pause is Pause.MARKET else TOKEN_AT
            now = datetime.combine(now.date(), over, IST)
        return now

    def asks_until(self, now: datetime) -> datetime:
        """When the next pause begins for whoever asks at ``now``."""
        day = now.date()
        while True:
            market = [self.quiet_hours(day)[0]] if self.is_trading_day(day) else []
            for clock in (self.night_ends(day), *market):
                if (start := datetime.combine(day, clock, IST)) > now:
                    return start
            day += DAY

    def last_closed(self, now: datetime) -> date:
        """The last trading day of NSE and BSE that is over."""
        _, over = self.quiet_hours(now.date())
        day = now.date() if now.time() >= over else now.date() - DAY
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
        """The last day MCX is done with."""
        day = now.date() if now.time() >= MCX_OVER else now.date() - DAY
        while not self.is_mcx_day(day):
            day -= DAY
        return day

    def is_before_a_break(self, session: date) -> bool:
        """Whether no trading day follows at once, so there is time to finish the week."""
        return not self.is_trading_day(session + timedelta(days=1))
