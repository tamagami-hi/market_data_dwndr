"""Dhan's warning that it may block the account (code 805), kept on the disk.

Nothing is sent for an hour after a warning, and after a second one not that day. The
container starts again by itself after a crash or a deploy, and must not forget it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.ist import DAY, day_start, ist_day

logger = logging.getLogger(__name__)

WARNED_SECONDS = 60 * 60.0


class BlockWatch:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        """``path``: where a warning is kept; without one it lives as long as the process."""
        self._path = path
        self._clock = clock
        self._until, self._on = _read(path)

    @property
    def until(self) -> float | None:
        """When something may be sent again, or ``None`` if it may be now."""
        return self._until if self._until is not None and self._clock() < self._until else None

    @property
    def warned_today(self) -> bool:
        return self._on == ist_day(self._clock())

    def note(self) -> tuple[float, bool]:
        """Dhan warned: until when to be silent, and whether it is the day's second time."""
        now = self._clock()
        today, is_second = ist_day(now), self.warned_today
        self._until = day_start(today + DAY) if is_second else now + WARNED_SECONDS
        self._on = today
        if self._path is not None:
            try:
                write_json(self._path, {"until": self._until, "on": today.isoformat()})
            except OSError as exc:
                logger.warning("Dhan's warning could not be written down (%s)", exc)
        return self._until, is_second


def _read(path: Path | None) -> tuple[float | None, date | None]:
    kept = (read_json(path) if path is not None else None) or {}
    until, day = kept.get("until"), kept.get("on")
    try:
        on = date.fromisoformat(day) if isinstance(day, str) else None
    except ValueError:
        on = None
    return (float(until) if isinstance(until, int | float) else None), on
