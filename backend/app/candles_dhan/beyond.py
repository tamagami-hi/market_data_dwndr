"""What Dhan says to the first request over its own number for a day.

Dhan documents 100,000 requests a day. The operator may allow the job more, to see what
happens then. That first one goes alone. If it is answered the job goes on; if it is not,
nothing more is asked that day. It is written down before it goes: after a crash nobody knows
what Dhan said to it, and a second one is not sent to find out.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.ist import ist_day, ist_time

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Said:
    day: date
    is_answer: bool
    words: str


class Beyond:
    def __init__(self, path: Path | None, clock: Callable[[], float]) -> None:
        """``path``: where it is kept; without one it lives as long as the process."""
        self._path = path
        self._clock = clock
        self._said = _read((read_json(path) if path is not None else None) or {})
        self._is_under_way = False

    @property
    def said(self) -> Said | None:
        """Today's answer, or ``None`` while there is none: the first request is still to be
        sent, or on its way."""
        if self._is_under_way or self._said is None:
            return None
        return self._said if self._said.day == ist_day(self._clock()) else None

    def sending(self, day: date, number: int) -> None:
        """The first one is about to go. Raises ``OSError`` if that cannot be written down."""
        self._is_under_way = True
        self._keep(Said(day, False, f"{self._which(day, number)}, was sent and has no answer"))

    def answered(self, day: date, number: int) -> None:
        self._note(Said(day, True, f"{self._which(day, number)}, was answered"))

    def failed(self, day: date, number: int, problem: str) -> Said:
        """``problem``: what came in place of an answer."""
        return self._note(Said(day, False, f"{self._which(day, number)}, failed: {problem}"))

    def forget(self) -> None:
        """It was not sent after all. ``OSError`` as above."""
        self._said, self._is_under_way = None, False
        if self._path is not None:
            self._path.unlink(missing_ok=True)

    def _note(self, said: Said) -> Said:
        self._is_under_way = False
        logger.warning("%s", said.words)
        try:
            self._keep(said)
        except OSError as exc:
            # What is on the disk then says that it has no answer, and nothing more is sent.
            logger.warning("that could not be written down (%s)", exc)
        return said

    def _keep(self, said: Said) -> None:
        self._said = said
        if self._path is not None:
            kept = {"day": f"{said.day}", "is_answer": said.is_answer, "words": said.words}
            write_json(self._path, kept)

    def _which(self, day: date, number: int) -> str:
        return f"Request {number:,} of {day.day} {day:%B}, at {ist_time(self._clock()):%H:%M:%S}"


def _read(kept: dict) -> Said | None:
    try:
        day = date.fromisoformat(kept["day"])
        return Said(day, kept["is_answer"] is True, str(kept["words"]))
    except (KeyError, TypeError, ValueError):
        return None
