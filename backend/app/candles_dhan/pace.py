"""How fast the job asks, shared by its workers.

Dhan allows a user 5 requests a second and 100,000 a day, everything on the account
together. It does not name its limit for an hour. On 25 December 2026 it refused this job
after about 9,340 requests within one, so the pace stays at 9,000.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from datetime import date

from app.candles_dhan.ist import ist_day

PER_SECOND = 2.5
PER_DAY = 80_000
# Kept back for a trading day's evening: a monthly expiry needs about 55,000.
EVENING_SHARE = 60_000
# Kept back during the night for the 28 minutes between the token and nine o'clock.
MORNING_SHARE = 4_300
REFUSED_WAIT_SECONDS = 60.0
HOUR_SECONDS = 3_600.0
SLOWER = 1.5
MUCH_SLOWER = 4.0
# After a warning of a block, midnight alone does not bring the full pace back.
SLOW_FOR_SECONDS = 12 * HOUR_SECONDS


class DayIsFull(Exception):
    """The day's share of requests is used up; the next starts at midnight."""


class ShareKept(Exception):
    """What is left of the day's share is kept for a later part of the day."""


class Pace:
    def __init__(
        self,
        asked: Mapping[date, int] | None = None,
        *,
        per_second: float = PER_SECOND,
        per_day: int = PER_DAY,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] = time.sleep,
    ) -> None:
        """``asked``: how many requests a day already had, from an earlier run."""
        self._asked_before = dict(asked or {})
        self._per_day = per_day
        self._first_gap = self._gap = 1 / per_second
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._day = ist_day(clock())
        self._asked = self._asked_before.get(self._day, 0)
        self._next = 0.0
        self._refusals = 0
        self._waiting_until = 0.0
        # How much the refusals of one hour have slowed it: the strongest counts. The hour that
        # was full stays full for some minutes, and says the same thing each time it is asked.
        self._slowed = 1.0
        self._slowed_until = 0.0
        self._slow_until = 0.0

    @property
    def per_second(self) -> float:
        """How fast it asks now, after what Dhan refused."""
        return 1 / self._gap

    @property
    def refusals(self) -> int:
        """How often Dhan refused for pace today."""
        return self._refusals

    def take(self, *, leave: int = 0) -> None:
        """Wait for this request's turn. ``leave``: how many of the day's it must not touch."""
        with self._lock:
            now = self._clock()
            today = ist_day(now)
            if today != self._day:
                self._day, self._asked = today, self._asked_before.get(today, 0)
                # Yesterday's refusals say nothing about today.
                self._refusals = 0
                if now >= self._slow_until:
                    self._gap = self._first_gap
                    self._slowed_until = 0.0
            if self._asked >= self._per_day:
                raise DayIsFull(f"{self._per_day:,} requests were asked on {today}")
            if leave and self._asked >= self._per_day - leave:
                raise ShareKept(f"{leave:,} requests are kept for later in the day")
            turn = max(now, self._next)
            self._next = turn + self._gap
            self._asked += 1
        if turn > now:
            self._sleep(turn - now)

    def slow_down(self, by: float = SLOWER) -> int:
        """Dhan refused for pace: wait, then ask more slowly. How often that has happened."""
        with self._lock:
            now = self._clock()
            # The workers' refusals of one moment are one refusal.
            if now >= self._waiting_until:
                self._refusals += 1
                if now >= self._slowed_until:
                    self._slowed = 1.0
                    self._slowed_until = now + HOUR_SECONDS
                self._waiting_until = now + REFUSED_WAIT_SECONDS
                self._next = self._waiting_until
            if by >= MUCH_SLOWER:
                self._slow_until = now + SLOW_FOR_SECONDS
            if by > self._slowed:
                self._gap *= by / self._slowed
                self._slowed = by
            return self._refusals
