"""Ends the job did not choose, noticed at its next start and told on the dashboard.

A job that the system ends for its memory, or that goes down with the server, can say nothing
of it. But the last picture it left does not say "stopped" then. A stop that was asked for
leaves a mark at once: Docker waits half a minute, and writing files can take longer.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from app.candles_dhan.files import read_json
from app.candles_dhan.ist import ist_time

logger = logging.getLogger(__name__)

# Beside the picture.
MARK = "asked-to-stop"
SHOWN_FOR = timedelta(days=3)
MOST_KEPT = 20
# While it asks, the job says something every few seconds; while it writes files or waits for a
# token it can be silent for longer and still be there.
SILENT_MS = 10 * 60_000
_SAID_SO = ("stopped", "no_account")
_BUSY = ("asking", "writing")


@dataclass(frozen=True)
class Restart:
    """``at_ms``: when the job was there again. ``reported_ms``: when it had last said something
    at work, if that was long before."""

    at_ms: int
    doing: str
    reported_ms: int | None = None


def note_asked(picture: Path | None) -> None:
    """The job is asked to stop. Called by a signal's handler, so it does very little."""
    if picture is None:
        return
    try:
        picture.with_name(MARK).touch()
    except OSError as exc:
        logger.warning("the mark of a wanted stop cannot be left (%s)", exc)


def restarts_at_start(picture: Path | None, now: float) -> tuple[Restart, ...]:
    """The restarts of the last days, the newest first, this start included if nobody asked
    for the end before it. Never raises: it is for the dashboard alone."""
    if picture is None:
        return ()
    was_asked = _take_mark(picture)
    left = read_json(picture)
    if left is None:
        return ()
    now_ms = int(now * 1_000)
    known = [*_this_one(left, now_ms, was_asked=was_asked), *_earlier(left)]
    return still_told(known, now)[:MOST_KEPT]


def still_told(restarts: Iterable[Restart], now: float) -> tuple[Restart, ...]:
    """A job can run on for weeks: what is old is no news any more."""
    oldest = int(now * 1_000) - SHOWN_FOR // timedelta(milliseconds=1)
    return tuple(one for one in restarts if one.at_ms >= oldest)


def words(one: Restart) -> str:
    told = f"{_clock(one.at_ms)}, while it {one.doing}"
    if one.reported_ms is None:
        return told
    return f"{told}. Before that it last reported on {_clock(one.reported_ms)}"


def _take_mark(picture: Path) -> bool:
    try:
        picture.with_name(MARK).unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("the mark of a wanted stop cannot be removed (%s)", exc)
    return True


def _this_one(left: dict, now_ms: int, *, was_asked: bool) -> Iterator[Restart]:
    state, last = left.get("state"), left.get("written_at_ms")
    if was_asked or state in _SAID_SO or not isinstance(last, int):
        return
    is_long = state in _BUSY and now_ms - last >= SILENT_MS
    yield Restart(now_ms, _doing(left), last if is_long else None)


def _doing(left: dict) -> str:
    state = left.get("state")
    if state == "writing":
        return "wrote files"
    if state in ("asking", "waiting") and not left.get("session"):
        return "was starting"
    if state != "asking":
        return "waited"
    current = left.get("current")
    step = current.get("step") if isinstance(current, dict) else None
    return f"asked for {step}" if step else "asked Dhan"


def _earlier(left: dict) -> Iterator[Restart]:
    kept = left.get("restarts")
    for one in kept if isinstance(kept, list) else ():
        try:
            last = one["reported_ms"]
            yield Restart(int(one["at_ms"]), str(one["doing"]), int(last) if last else None)
        except (KeyError, TypeError, ValueError):
            logger.warning("an earlier restart cannot be read and is left out")


def _clock(ms: int) -> str:
    moment = ist_time(ms / 1_000)
    return f"{moment.day} {moment:%b, %H:%M}"
