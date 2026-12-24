"""The job as a service: when to run, when to fetch the token, and what to do after a fault.

It never ends by itself. A container that exits is started again at once, and a loop of
restarts would send code after code to the token service.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from app.candles_dhan.files import write_json
from app.candles_dhan.ist import DAY, at, ist_time
from app.candles_dhan.report import as_json, as_text
from app.candles_dhan.sessions import MCX_OVER, OPENS, TOKEN_AT, Sessions
from app.candles_dhan.token import NoToken

logger = logging.getLogger(__name__)

AFTER_A_FAULT_SECONDS = 10 * 60.0
LEAST_WAIT_SECONDS = 5.0


class Service:
    def __init__(
        self,
        run,
        keeper,
        sessions: Sessions,
        report_path: Path,
        *,
        waiting: Callable[[], list[str]],
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] = time.sleep,
        say: Callable[[str], None] = logger.info,
    ) -> None:
        self._run = run
        self._keeper = keeper
        self._sessions = sessions
        self._report_path = report_path
        self._waiting = waiting
        self._clock = clock
        self._sleep = sleep
        self._say = say
        # A fresh start fetches its token when it first needs one.
        self._token_day = self._last_token_day()

    def forever(self, stopping: Callable[[], bool]) -> None:
        while not stopping():
            wake = self.step()
            self._say(f"next at {ist_time(wake):%a %d %b %H:%M:%S}")
            self._sleep(max(wake - self._clock(), 0))

    def step(self) -> float:
        """Do what is due now and return when to look again."""
        self._renew_token()
        now = self._now()
        if self._sessions.is_quiet(now):
            return self._sessions.may_ask_from(now).timestamp()
        self._run.deadline = self._next_token_time()
        try:
            report = self._run.once()
        except Exception as exc:  # noqa: BLE001 - whatever it is, the job goes on later
            logger.exception("the run failed")
            self._say(f"the run failed ({type(exc).__name__}: {exc}); trying again later")
            return self._clock() + AFTER_A_FAULT_SECONDS
        kept = as_json(report, self._waiting())
        write_json(self._report_path, kept)
        self._say(as_text(kept))
        moments = [self._next_token_time(), *self._closings()]
        if report.resume_at is not None:
            moments.append(report.resume_at)
        return max(min(moments), self._clock() + LEAST_WAIT_SECONDS)

    def _renew_token(self) -> None:
        """At 08:31:37 each morning, by when the account has been logged in."""
        day = self._last_token_day()
        if day == self._token_day:
            return
        self._token_day = day
        try:
            self._keeper.renew()
        except NoToken as exc:
            self._say(f"no Dhan token this morning ({exc}); asked for again when it is needed")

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
