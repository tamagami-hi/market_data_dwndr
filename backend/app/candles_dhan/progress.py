"""What the job is doing right now, for the dashboard's page.

One small file, replaced every few seconds while the job asks and at every change. The backend
reads it from a folder of the live data that holds nothing else. It is a picture and no
record: nothing is decided from it, and when it cannot be written the job goes on without it.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
from enum import StrEnum
from pathlib import Path

from app import __version__
from app.candles_dhan.order import Phase, Work
from app.candles_dhan.restarts import Restart, still_told, words
from app.candles_dhan.week import Week
from app.candles_dhan.week import as_json as week_json

logger = logging.getLogger(__name__)

SCHEMA = 1
EVERY_SECONDS = 5.0
# Counting the week reads the whole store.
WEEK_EVERY_SECONDS = 10 * 60.0
MOST_RECENT = 30
# Of each kind of trouble so many are named; the number says how many there are.
MOST_NAMED = 40
# An exception can say a lot. The backend refuses a picture with a text of over 2,000.
MOST_LETTERS = 600


class State(StrEnum):
    ASKING = "asking"
    WRITING = "writing"
    WAITING = "waiting"
    QUIET = "quiet"
    NO_ACCOUNT = "no_account"
    STOPPED = "stopped"


@dataclass(frozen=True)
class Step:
    """One phase of an evening, over all of the evening's runs."""

    done: int = 0
    of: int = 0
    with_candles: int = 0


@dataclass(frozen=True)
class Current:
    step: str
    title: str
    done: int
    of: int
    with_candles: int
    since_ms: int


class Progress:
    def __init__(
        self,
        path: Path | None = None,
        *,
        writes_from: date | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Without a ``path`` it keeps count and writes nothing."""
        # Brought by who knows: the week's count, the requests sent, and what went wrong.
        self.week: Callable[[], Week | None] | None = None
        self.requests: Callable[[], Mapping[str, float]] = dict
        self.troubles: Callable[[], Mapping[str, Iterable[str]]] = dict
        self.token: Callable[[], Mapping[str, object] | None] = lambda: None
        self.hours: Callable[[], Mapping[str, object] | None] = lambda: None
        # The starts of the last days that nobody asked for. The next start reads them here.
        self.restarts: tuple[Restart, ...] = ()
        self._path = path
        self._writes_from = writes_from
        self._clock = clock
        self._state, self._why, self._until = State.WAITING, None, None
        self._pause: str | None = None
        self._session: date | None = None
        self._mcx_day: date | None = None
        self._steps: dict[Phase, Step] = {}
        self._current: Current | None = None
        self._recent: deque[dict] = deque(maxlen=MOST_RECENT)
        self._week: dict | None = None
        self._week_at = self._written_at = 0.0
        self._could_write = True

    # --- what the job tells ---------------------------------------------------------------

    def state(
        self,
        state: State,
        why: str | None = None,
        until: float | None = None,
        *,
        pause: str | None = None,
    ) -> None:
        """``pause``: which of the operator's pauses it is, when the state is quiet."""
        self._state, self._why, self._until, self._pause = state, why, until, pause
        if state is not State.ASKING and state is not State.WRITING:
            self.end()
        self.write()

    def evening(self, session: date, mcx_day: date) -> None:
        """A run begins. The steps of an evening go on over all its runs."""
        if session != self._session:
            self._steps = {}
        self._session, self._mcx_day = session, mcx_day

    def plan(
        self, works: Iterable[Work], done: Mapping[Phase, tuple[int, int]] | None = None
    ) -> None:
        """What is left to ask, by phase: a phase's sum is what is done and what is left.

        ``done``: by phase, how many are done and how many of these have candles, as the store
        has it. That goes before the count of this process, which a restart begins anew. The
        phases it does not name are only known here."""
        left: dict[Phase, int] = {}
        for work in works:
            left[work.phase] = left.get(work.phase, 0) + len(work.items)
        known = {
            **self._steps,
            **{
                phase: Step(done=count, with_candles=with_candles)
                for phase, (count, with_candles) in (done or {}).items()
            },
        }
        self._steps = {
            phase: replace(step, of=step.done + left.get(phase, 0))
            for phase in Phase
            if (step := known.get(phase, Step())).done or left.get(phase)
        }

    def begin(self, phase: Phase, title: str, of: int) -> None:
        self.end()
        self._current = Current(phase.value, title, 0, of, 0, self._now_ms())
        step = self._steps.get(phase, Step())
        # A phase that is not in the plan makes itself known when it begins.
        self._steps[phase] = replace(step, of=max(step.of, step.done + of))
        self.write(is_urgent=False)

    def count(self, phase: Phase, *, has_candles: bool) -> None:
        """One instrument was answered."""
        step = self._steps.get(phase, Step())
        done = step.done + 1
        self._steps[phase] = Step(done, max(step.of, done), step.with_candles + has_candles)
        if self._current is not None and self._current.step == phase.value:
            now = self._current
            self._current = replace(
                now,
                done=now.done + 1,
                of=max(now.of, now.done + 1),
                with_candles=now.with_candles + has_candles,
            )
        self.write(is_urgent=False)

    def still_here(self) -> None:
        """An answer that brought nothing is a sign of life too."""
        self.write(is_urgent=False)

    def end(self) -> None:
        """What was being asked is over, and goes to the list of the latest."""
        if self._current is not None and self._current.done:
            self._recent.appendleft({**asdict(self._current), "at_ms": self._now_ms()})
        self._current = None

    # --- the file -------------------------------------------------------------------------

    def write(self, *, is_urgent: bool = True) -> None:
        """Never raises. What is not urgent waits until the last picture is old enough."""
        now = self._clock()
        if self._path is None or (not is_urgent and now - self._written_at < EVERY_SECONDS):
            return
        self._written_at = now
        try:
            data = json.dumps(self._picture(now)).encode()
            partial = self._path.with_name(f".{self._path.name}.partial")
            partial.write_bytes(data)
            os.replace(partial, self._path)
        except Exception as exc:  # noqa: BLE001 - a picture is never worth a night
            if self._could_write:
                logger.warning("the progress for the dashboard cannot be written (%s)", exc)
            self._could_write = False
        else:
            self._could_write = True

    def _picture(self, now: float) -> dict:
        is_time = now - self._week_at >= WEEK_EVERY_SECONDS or self._state is State.WAITING
        if self.week is not None and is_time:
            self._week_at = now
            self._week = self._counted_week()
        restarts = still_told(self.restarts, now)
        troubles = {
            "restarts": [words(one) for one in restarts],
            **{name: list(some) for name, some in self.troubles().items()},
        }
        return {
            "schema": SCHEMA,
            "version": __version__,
            "written_at_ms": int(now * 1_000),
            "state": self._state.value,
            "why": _short(self._why) if self._why else None,
            "until_ms": int(self._until * 1_000) if self._until is not None else None,
            "pause": self._pause,
            "token": self._told(self.token),
            "hours": self._told(self.hours),
            "session": f"{self._session}" if self._session else None,
            "mcx_day": f"{self._mcx_day}" if self._mcx_day else None,
            "writes_from": f"{self._writes_from}" if self._writes_from else None,
            "current": asdict(self._current) if self._current else None,
            "steps": [
                {"step": phase.value, **asdict(self._steps[phase])}
                for phase in Phase
                if phase in self._steps
            ],
            "recent": list(self._recent),
            "restarts": [asdict(one) for one in restarts],
            "requests": dict(self.requests()),
            "week": self._week,
            "troubles": [
                {
                    "kind": name,
                    "count": len(some),
                    "names": [_short(one) for one in some[:MOST_NAMED]],
                }
                for name, some in troubles.items()
                if some
            ],
        }

    def _told(self, what: Callable[[], Mapping[str, object] | None]) -> dict | None:
        try:
            found = what()
        except Exception:  # noqa: BLE001 - the rest of the picture is still worth showing
            logger.warning("a part of the dashboard's picture is missing", exc_info=True)
            return None
        return dict(found) if found is not None else None

    def _counted_week(self) -> dict | None:
        try:
            week = self.week()
        except Exception:  # noqa: BLE001 - the rest of the picture is still worth showing
            logger.warning("the week could not be counted for the dashboard", exc_info=True)
            return None
        # Before the first list there is nothing to count, and nothing is complete either.
        return week_json(week) if week is not None and week.due else None

    def _now_ms(self) -> int:
        return int(self._clock() * 1_000)


def _short(text: str) -> str:
    return text if len(text) <= MOST_LETTERS else f"{text[: MOST_LETTERS - 1]}…"
