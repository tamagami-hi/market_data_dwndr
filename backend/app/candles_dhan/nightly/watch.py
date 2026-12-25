"""Starts the looks beside the job, each as a process of its own.

The job may be asking all night, so a look cannot wait for its end. In its own process it can
neither block the asking nor take its memory: if the container runs short, the system ends
the look first.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path

from app.candles_dhan.ist import ist_time
from app.candles_dhan.nightly.looks import due, first_list
from app.candles_dhan.sessions import Pause, Sessions

logger = logging.getLogger(__name__)

EVERY_SECONDS = 60.0
# A look takes minutes. One that hangs is ended, and so is one that reaches the market's hours.
MOST_SECONDS = 60 * 60.0
AGAIN_AFTER_SECONDS = 15 * 60.0
MOST_TRIES = 3
_POLL_SECONDS = 1.0
_NICE = 15
_OOM_SCORE = Path("/proc/self/oom_score_adj")


class Watch:
    def __init__(
        self,
        root: Path,
        into: Path,
        sessions: Sessions,
        *,
        until: date | None,
        start: Callable[[date], subprocess.Popen] | None = None,
        clock: Callable[[], float] = time.time,
        say: Callable[[str], None] = logger.info,
    ) -> None:
        """``sessions``: this watch's own, since the job's are read in another thread.
        ``until``: the first day FYERS writes no more."""
        self._root, self._into = root, into
        self._sessions = sessions
        self._until = until
        self._start = start or _start
        self._clock = clock
        self._say = say
        self._tries: Counter[tuple[date, float]] = Counter()
        self._not_before = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._forever, name="nightly", daemon=True)

    def begin(self) -> None:
        self._thread.start()

    def end(self) -> None:
        """Stop looking. A look under way is ended: the next start makes it anew."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:  # noqa: BLE001 - never the job's trouble
                logger.exception("the comparison with FYERS could not be started")
            self._stop.wait(EVERY_SECONDS)

    def step(self) -> None:
        """Start the look that is due, if any, and wait for its end."""
        if self._clock() < self._not_before:
            return
        now = ist_time(self._clock())
        first = first_list(self._root)
        given_up = {look for look, tries in self._tries.items() if tries >= MOST_TRIES}
        days = {"first": first, "until": self._until}
        found = due(self._into, now, self._sessions, **days, given_up=given_up)
        if found is None:
            return
        self._tries[found] += 1
        day, _ = found
        code = self._wait_for(self._start(day))
        if code != 0 and not self._stop.is_set():
            self._not_before = self._clock() + AGAIN_AFTER_SECONDS
            left = MOST_TRIES - self._tries[found]
            again = "tried again in a quarter of an hour" if left else "given up until the next"
            self._say(f"the comparison of {day} with FYERS failed (exit {code}); {again}")

    def _wait_for(self, look: subprocess.Popen) -> int | None:
        until = self._clock() + MOST_SECONDS
        while (code := look.poll()) is None:
            is_market = self._sessions.pause(ist_time(self._clock())) is Pause.MARKET
            if is_market or self._clock() > until or self._stop.is_set():
                look.terminate()
                return look.wait()
            self._stop.wait(_POLL_SECONDS)
        return code


def _start(day: date) -> subprocess.Popen:
    command = [sys.executable, "-m", "app.candles_dhan", "nightly", "--day", f"{day}"]
    return subprocess.Popen(command, stdin=subprocess.DEVNULL)


def step_back() -> None:
    """A look comes after everything else: for the processor, and when memory runs short."""
    os.nice(_NICE)
    try:
        _OOM_SCORE.write_text("1000")
    except OSError as exc:
        logger.warning("the look keeps its rank when memory runs short (%s)", exc)
