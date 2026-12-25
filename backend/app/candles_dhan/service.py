"""The job as a service: when to run, when to fetch the token, and what to do after a fault.

Once started it never ends by itself: a fault is told and the job goes on later. It only
refuses to start, before any code is sent, when a setting or the folder is wrong.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from app.candles_dhan.files import write_json
from app.candles_dhan.ist import DAY, at, ist_time
from app.candles_dhan.progress import Progress, State
from app.candles_dhan.report import as_json, as_text
from app.candles_dhan.run import Report
from app.candles_dhan.sessions import (
    MCX_OVER,
    OPENS,
    PAUSES_AT,
    QUIET_FROM,
    TOKEN_AT,
    Sessions,
)
from app.candles_dhan.token import NoToken
from app.candles_dhan.week import Week

logger = logging.getLogger(__name__)

AFTER_A_FAULT_SECONDS = 10 * 60.0
LEAST_WAIT_SECONDS = 5.0
# How often a job whose day is full looks whether the operator allows it more.
LOOK_SECONDS = 15.0


class Service:
    def __init__(
        self,
        run,
        keeper,
        sessions: Sessions,
        report_path: Path,
        *,
        waiting: Callable[[], list[str]],
        week: Callable[[], Week | None] = lambda: None,
        progress: Progress | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] = time.sleep,
        say: Callable[[str], None] = logger.info,
    ) -> None:
        self._run = run
        self._keeper = keeper
        self._sessions = sessions
        self._report_path = report_path
        self._waiting = waiting
        self._week = week
        self._progress = progress or Progress()
        self._progress.token, self._progress.hours = self._told_token, self._told_hours
        # Why the last run stopped before its end, if it did.
        self._stopped: str | None = None
        # The day's number of requests, if the run just ended for that alone.
        self._full_at: int | None = None
        self._clock = clock
        self._sleep = sleep
        self._say = say
        # A fresh start fetches its token when it first needs one.
        self._token_day = self._last_token_day()
        self._token_again: float | None = None

    def forever(self, stopping: Callable[[], bool]) -> None:
        while not stopping():
            wake = self.step()
            pause = self._sessions.pause(self._now())
            state = State.WAITING if pause is None else State.QUIET
            self._progress.state(state, self._stopped, until=wake, pause=pause)
            self._say(f"next at {ist_time(wake):%a %d %b %H:%M:%S}")
            self._rest(wake, stopping)
        self._progress.state(State.STOPPED)

    def _rest(self, wake: float, stopping: Callable[[], bool]) -> None:
        """Until ``wake``, or until the operator allows more requests a day if that is all the
        job waits for."""
        if self._full_at is None:
            self._sleep(max(wake - self._clock(), 0))
            return
        while (left := wake - self._clock()) > 0 and not stopping():
            if self._run.most_a_day > self._full_at:
                self._say(f"up to {self._run.most_a_day:,} requests a day now: it goes on")
                return
            self._sleep(min(left, LOOK_SECONDS))

    def step(self) -> float:
        """Do what is due now and return when to look again."""
        self._full_at = None
        self._renew_token()
        now = self._now()
        if self._sessions.is_quiet(now):
            self._stopped = None
            opens = self._sessions.may_ask_from(now).timestamp()
            return self._first_of([opens, self._next_token_time()])
        self._run.deadline = self._next_token_time()
        try:
            report = self._run.once()
        except Exception as exc:  # noqa: BLE001 - whatever it is, the job goes on later
            logger.exception("the run failed")
            again = self._clock() + AFTER_A_FAULT_SECONDS
            stopped = f"the run failed ({type(exc).__name__}: {exc})"
            self._tell(Report(began=now.timestamp(), ended=self._clock(), stopped=stopped), again)
            self._stopped = stopped
            return self._first_of([again, self._next_token_time()])
        self._tell(report, report.resume_at)
        self._stopped, self._full_at = report.stopped, self._run.full_at
        moments = [self._next_token_time(), *self._closings()]
        if report.resume_at is not None:
            moments.append(report.resume_at)
        return self._first_of(moments)

    def _first_of(self, moments: list[float]) -> float:
        """The first moment of these, or when the token service said to try again."""
        again = [self._token_again] if self._token_again is not None else []
        return max(min([*moments, *again]), self._clock() + LEAST_WAIT_SECONDS)

    def _tell(self, report: Report, resume_at: float | None) -> None:
        kept = as_json(replace(report, resume_at=resume_at), self._waiting(), self._counted())
        self._say(as_text(kept))
        try:
            write_json(self._report_path, kept)
        except OSError as exc:
            self._say(f"the report could not be written ({exc})")

    def _counted(self) -> Week | None:
        try:
            return self._week()
        except Exception as exc:  # noqa: BLE001 - a report without it is still a report
            logger.exception("the week could not be counted")
            self._say(f"the week could not be counted ({type(exc).__name__}: {exc})")
            return None

    def _renew_token(self) -> None:
        """At 08:31:37 every morning, and again when the service said to: a token is not
        a download, so the market's hours do not matter. A refused code is not repeated."""
        day = self._last_token_day()
        is_time_again = self._token_again is not None and self._clock() >= self._token_again
        if day == self._token_day and not is_time_again:
            return
        self._token_day, self._token_again = day, None
        try:
            self._keeper.renew()
        except NoToken as exc:
            self._token_again = exc.retry_at
            when = f"at {ist_time(exc.retry_at):%H:%M:%S}" if exc.retry_at else "when it is needed"
            self._say(f"no Dhan token ({exc}); asked for again {when}")

    def _told_token(self) -> dict[str, object]:
        """The token for the dashboard: when it came, until when it holds, when the next is
        due. Never the token itself."""
        found = self._keeper.status()
        moments = [self._next_token_time(), self._token_again, found.again_at]
        coming = [moment for moment in moments if moment is not None and moment > self._clock()]
        return {
            "state": found.state,
            "fetched_at_ms": _ms(found.fetched_at),
            "ends_at_ms": _ms(found.ends_at),
            "next_at_ms": _ms(min(coming, default=None)),
            "why": found.why,
        }

    def _told_hours(self) -> dict[str, object]:
        """Today's hours. A special session has its own."""
        today = self._now().date()
        first, last = self._sessions.quiet_hours(today)
        pauses = PAUSES_AT if first == QUIET_FROM else first
        return {
            "token_at": f"{TOKEN_AT:%H:%M:%S}",
            "pause_from": f"{pauses:%H:%M}",
            "pause_until": f"{last:%H:%M}",
            "ends_at": f"{self._sessions.night_ends(today):%H:%M}",
            "ends_tomorrow": f"{self._sessions.night_ends(today + DAY):%H:%M}",
            "pauses_today": self._sessions.is_trading_day(today),
        }

    def _last_token_day(self) -> date:
        now = self._now()
        return now.date() if now.time() >= TOKEN_AT else now.date() - DAY

    def _next_token_time(self) -> float:
        return at(self._last_token_day() + DAY, TOKEN_AT)

    def _closings(self) -> list[float]:
        """The next moments at which a day of NSE or of MCX is over."""
        now = self._clock()
        today = self._now().date()
        moments = [at(day, clock) for day in (today, today + DAY) for clock in (OPENS, MCX_OVER)]
        return [moment for moment in moments if moment > now]

    def _now(self) -> datetime:
        return ist_time(self._clock())


def _ms(moment: float | None) -> int | None:
    return int(moment * 1_000) if moment is not None else None
