"""Dhan's warning that it may block the account (code 805), kept on the disk.

Nothing is sent for an hour after a warning, and after a second one not that day. The
container starts again by itself after a crash or a deploy, and must not forget it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.ist import DAY, day_start, ist_day
from app.candles_dhan.pace import SLOW_FOR_SECONDS

logger = logging.getLogger(__name__)

WARNED_SECONDS = 60 * 60.0


class BlockWatch:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        """``path``: where a warning is kept; without one it lives as long as the process."""
        self._path = path
        self._clock = clock
        self._until, self._at = _read(path)

    @property
    def until(self) -> float | None:
        """When something may be sent again, or ``None`` if it may be now."""
        return self._until if self._until is not None and self._clock() < self._until else None

    @property
    def is_recent(self) -> bool:
        """Whether the pace should still be slower for the last warning."""
        return self._at is not None and self._clock() < self._at + SLOW_FOR_SECONDS

    def note(self) -> tuple[float, bool]:
        """Dhan warned: until when to be silent, and whether it is the day's second time."""
        now = self._clock()
        today = ist_day(now)
        is_second = self._at is not None and ist_day(self._at) == today
        self._until = day_start(today + DAY) if is_second else now + WARNED_SECONDS
        self._at = now
        if self._path is not None:
            try:
                write_json(self._path, {"until": self._until, "at": now})
            except OSError as exc:
                logger.warning("Dhan's warning could not be written down (%s)", exc)
        return self._until, is_second


def _read(path: Path | None) -> tuple[float | None, float | None]:
    kept = (read_json(path) if path is not None else None) or {}
    until, warned_at = (
        float(value) if isinstance(value := kept.get(name), int | float) else None
        for name in ("until", "at")
    )
    return until, warned_at
