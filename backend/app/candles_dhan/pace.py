"""How fast the job asks, shared by its workers.

Dhan allows a user 5 requests a second and 100,000 a day, everything on the account
together. It does not name its limit for an hour. On 25 December 2026 it refused this job
after about 9,340 requests within one, so the pace stays at 9,000.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date

from app.candles_dhan.ist import ist_day
from app.ops.candle_requests import DEFAULT, DOCUMENTED

logger = logging.getLogger(__name__)

PER_SECOND = 2.5
# Until the operator sets another number on the dashboard.
PER_DAY = DEFAULT
# Kept back for a trading day's evening: a monthly expiry needs about 55,000.
EVENING_SHARE = 60_000
# Kept back during the night for the 28 minutes between the token and nine o'clock.
MORNING_SHARE = 4_300
REFUSED_WAIT_SECONDS = 60.0
HOUR_SECONDS = 3_600.0
SLOWER = 1.5
MUCH_SLOWER = 4.0
# An hour without a refusal brings the full pace back. Not after this many in a day: then the
# limit is really lower, and going back up would only meet it again.
QUIET_SECONDS = HOUR_SECONDS
MOST_PACE_REFUSALS = 5
# After a warning of a block, midnight alone does not bring the full pace back.
SLOW_FOR_SECONDS = 12 * HOUR_SECONDS


class NoRoom(Exception):
    """Nothing may be asked now. ``most``: the day's number that was in force."""

    def __init__(self, words: str, most: int) -> None:
        super().__init__(words)
        self.most = most


class DayIsFull(NoRoom):
    """The day's share of requests is used up; the next starts at midnight."""


class ShareKept(NoRoom):
    """What is left of the day's share is kept for a later part of the day."""


class AtDhansNumber(Exception):
    """Dhan's own number for a day is reached; the next request is one over it."""


class Pace:
    def __init__(
        self,
        asked: Mapping[date, int] | None = None,
        *,
        per_second: float = PER_SECOND,
        per_day: int | Callable[[], int] = PER_DAY,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] = time.sleep,
    ) -> None:
        """``asked``: how many requests a day already had, from an earlier run. ``per_day``: the
        most of a day, or what tells it: the operator may change it while the job asks."""
        self._asked_before = dict(asked or {})
        self._per_day = per_day if callable(per_day) else lambda: per_day
        self._first_gap = self._gap = 1 / per_second
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._day = ist_day(clock())
        self._asked = self._asked_before.get(self._day, 0)
        self._next = 0.0
        self._refusals = 0
        self._last_refused = 0.0
        self._waiting_until = 0.0
        # How much the refusals of one hour have slowed it: the strongest counts. The hour that
        # was full stays full for some minutes, and says the same thing each time it is asked.
        self._slowed = 1.0
        self._slowed_until = 0.0
        # After a warning of a block, until the midnight that lifts it; otherwise 0.
        self._slow_until = 0.0

    @property
    def per_second(self) -> float:
        """How fast it asks now, after what Dhan refused."""
        return 1 / (self._first_gap if self._is_quiet_again(self._clock()) else self._gap)

    @property
    def per_day(self) -> int:
        """The most that may be asked in a day, as it is set now."""
        return self._per_day()

    @property
    def refusals(self) -> int:
        """How often Dhan refused for pace today."""
        return self._refusals

    @staticmethod
    def is_beyond(number: int) -> bool:
        """Whether the day's request of this number is one over what Dhan documents."""
        return number > DOCUMENTED

    def take(self, *, leave: int = 0, may_go_beyond: bool = False) -> int:
        """Wait for this request's turn, and say the how-manieth of the day it is. ``leave``: how
        many of the day's it must not touch. ``may_go_beyond``: whether it may be one over
        Dhan's own number."""
        with self._lock:
            now = self._clock()
            today = ist_day(now)
            if today != self._day:
                self._day, self._asked = today, self._asked_before.get(today, 0)
                # Yesterday's refusals say nothing about today.
                self._refusals = 0
                if now >= self._slow_until:
                    self._slow_until = 0.0
                    self._ask_at_full_pace()
            self._recover(now)
            most = self.per_day
            if self._asked >= most:
                words = f"{self._asked:,} requests were asked on {today}, of {most:,}"
                raise DayIsFull(words, most)
            if leave and self._asked >= most - leave:
                raise ShareKept(f"{leave:,} requests are kept for later in the day", most)
            if self._asked >= DOCUMENTED and not may_go_beyond:
                raise AtDhansNumber
            turn = max(now, self._next)
            self._next = turn + self._gap
            self._asked += 1
            number = self._asked
        if turn > now:
            self._sleep(turn - now)
        return number

    def slow_down(self, by: float = SLOWER) -> int:
        """Dhan refused for pace: wait, then ask more slowly. How often that has happened."""
        with self._lock:
            now = self._clock()
            self._recover(now)
            # The workers' refusals of one moment are one refusal.
            if now >= self._waiting_until:
                self._refusals += 1
                if now >= self._slowed_until:
                    self._slowed = 1.0
                    self._slowed_until = now + HOUR_SECONDS
                self._waiting_until = now + REFUSED_WAIT_SECONDS
                self._next = self._waiting_until
            self._last_refused = now
            if by >= MUCH_SLOWER:
                self._slow_until = now + SLOW_FOR_SECONDS
            if by > self._slowed:
                self._gap *= by / self._slowed
                self._slowed = by
            return self._refusals

    def _is_quiet_again(self, now: float) -> bool:
        """Slower for a few refusals alone, and none for an hour."""
        return (
            self._gap > self._first_gap
            and not self._slow_until
            and self._refusals < MOST_PACE_REFUSALS
            and now >= self._last_refused + QUIET_SECONDS
        )

    def _recover(self, now: float) -> None:
        if self._is_quiet_again(now):
            self._ask_at_full_pace()
            logger.info("an hour without a refusal; %.1f requests a second again", 1 / self._gap)

    def _ask_at_full_pace(self) -> None:
        self._gap = self._first_gap
        self._slowed = 1.0
        self._slowed_until = 0.0
