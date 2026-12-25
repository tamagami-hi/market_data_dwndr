"""When a day is looked at, one look at it, and what is kept of it."""

from __future__ import annotations

import fcntl
import time as clocks
from collections.abc import Callable, Container, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path

from app.candles_dhan.catalogue import LISTS
from app.candles_dhan.dayfile import TIMEFRAME
from app.candles_dhan.files import make_folder, read_json, write_json, write_whole
from app.candles_dhan.ist import at, ist_time
from app.candles_dhan.nightly.against import compare_day
from app.candles_dhan.nightly.night import write_night
from app.candles_dhan.nightly.numbers import SCHEMA, as_numbers, day_of, is_complete
from app.candles_dhan.nightly.standing import standing, table
from app.candles_dhan.nightly.words import report
from app.candles_dhan.sessions import Pause, Sessions

# In the candle folder, beside the trial's.
FOLDER = Path("_trial") / "dhan-nightly"
DAYS, REPORTS = "days", "reports"
# Days after the day itself, and the time. By ten Dhan has answered for all that a day file
# waits for; FYERS writes stock options until about midnight and MCX after it, and fetches
# what expired in its next round.
LOOKS = ((0, time(22, 0)), (1, time(1, 0)), (1, time(7, 0)), (1, time(20, 30)))
# Once more, but only if something was not finished by then.
LAST_LOOK = (2, time(7, 0))
_DAYS_BACK = 3


class LookBusy(Exception):
    """Another look is under way."""


def moments(day: date, kept: dict | None = None) -> list[float]:
    """When ``day`` is looked at. ``kept``: what the last look found."""
    looks = LOOKS if kept is not None and is_complete(kept) else (*LOOKS, LAST_LOOK)
    return [at(day + timedelta(days=later), clock) for later, clock in looks]


def due(
    into: Path,
    now: datetime,
    sessions: Sessions,
    *,
    first: date | None,
    until: date | None,
    given_up: Container[tuple[date, float]] = (),
) -> tuple[date, float] | None:
    """The newest day that waits for a look, and the moment it was due. ``first``: the day of
    Dhan's first list. ``until``: the first day FYERS writes no more.
    ``given_up``: looks that failed too often."""
    if first is None or sessions.pause(now) is Pause.MARKET:
        return None
    for back in range(_DAYS_BACK + 1):
        day = now.date() - timedelta(days=back)
        is_ours = until is not None and day >= until
        if day < first or is_ours or not sessions.is_trading_day(day):
            continue
        kept = read_day(into, day)
        passed = [moment for moment in moments(day, kept) if moment <= now.timestamp()]
        is_waiting = passed and (kept is None or kept["looked_at"] < passed[-1])
        if is_waiting and (day, passed[-1]) not in given_up:
            return day, passed[-1]
    return None


def first_list(root: Path) -> date | None:
    """The day of Dhan's first list, from the names on the disk: the store is the job's."""
    days = sorted(path.name[:10] for path in (root / LISTS).glob("*.csv.zst"))
    return date.fromisoformat(days[0]) if days else None


def look_at(
    root: Path,
    into: Path,
    day: date,
    sessions: Sessions,
    *,
    clock: Callable[[], float] = clocks.time,
    say: Callable[[str], None] = lambda text: None,
) -> dict:
    """Write the day's files into ``into``, hold them against FYERS' in ``root`` and keep what
    was found, as numbers and as a report."""
    with _alone(into):
        began = clock()
        before = read_day(into, day)
        with_mcx = sessions.last_mcx_closed(ist_time(began)) >= day
        night = write_night(
            root,
            into,
            day,
            after=_filed_upto(into, before, with_mcx=with_mcx),
            with_mcx=with_mcx,
            clock=clock,
            say=say,
        )
        found = compare_day(
            into,
            root,
            day,
            night.asked,
            awaited=night.awaited,
            with_mcx=with_mcx,
            is_special=sessions.is_special(day),
        )
        look = before["look"] + 1 if before else 1
        kept = as_numbers(found, night, look=look, looked_at=began)
        write_json(_numbers(into, day), kept)
        write_whole(report_path(into, day), _text(into, kept).encode())
        return kept


def _filed_upto(into: Path, before: dict | None, *, with_mcx: bool) -> int:
    """The last answer that is in the files. Once MCX's day is over all are gone through
    again: what expired there may have been answered in the evening alone."""
    if before is None or not (into / TIMEFRAME).is_dir():
        return 0
    night = before["night"]
    return night["upto"] if night["with_mcx"] == with_mcx else 0


def _text(into: Path, kept: dict) -> str:
    days = all_days(into)
    return report(kept, standing(days), table(days))


# --- what is kept ----------------------------------------------------------------------------


def all_days(into: Path) -> list[dict]:
    found = [_checked(read_json(path)) for path in (into / DAYS).glob("*.json")]
    return sorted((kept for kept in found if kept is not None), key=day_of)


def read_day(into: Path, day: date) -> dict | None:
    return _checked(read_json(_numbers(into, day)))


def report_path(into: Path, day: date) -> Path:
    return into / REPORTS / f"{day}.md"


def _numbers(into: Path, day: date) -> Path:
    return into / DAYS / f"{day}.json"


def _checked(kept: dict | None) -> dict | None:
    """Another version's numbers are made anew, not guessed at."""
    return kept if kept is not None and kept.get("schema") == SCHEMA else None


@contextmanager
def _alone(into: Path) -> Iterator[None]:
    make_folder(into)
    with (into / "lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LookBusy("another look is under way") from None
        yield
