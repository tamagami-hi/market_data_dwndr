"""What a session asks for, in the order of what would be lost.

Dhan serves a contract only while it lives. So what expires today comes first, and among
it the futures, which nothing can replace. One request covers 90 days, so a contract that
no day file is waiting for is asked about once a week, and at once when it expires soon.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from app.candles_dhan.catalogue import Key, key_of
from app.candles_dhan.instruments import (
    CASH_SEGMENT,
    INDEX_SEGMENT,
    MCX_SEGMENT,
    Instrument,
)
from app.candles_dhan.ist import DAY
from app.candles_dhan.store import NOTHING, Held

# Dhan's limit is 90 days a request; both ends and its open end stay inside it.
WINDOW_DAYS = 88
# After an absence longer than a window, a contract is asked again from a little before.
OVERLAP_DAYS = 7
REST_DAYS = 7
SOON_DAYS = 7
# Every expiry of these is kept as a day file (SRC-26).
EVERY_EXPIRY = (("NSE", "NIFTY"), ("BSE", "SENSEX"))
_FIRST_SPOTS = ("INDIA VIX", "NIFTY", "SENSEX")
_INDEX_OPTIONS = "OPTIDX"
_BSE = "BSE"


class Phase(StrEnum):
    SPOTS = "index spots"
    EXPIRING = "expiring today"
    MCX_EARLY = "expiring on MCX today, so far"
    LATE = "expired unheld, once more"
    NEAREST = "nearest expiries"
    FUTURES = "futures"
    CASH = "cash stocks"
    LATER = "later expiries of NIFTY and SENSEX"
    GAPS = "days that futures still lack"
    MCX = "MCX"
    REST = "all other expiries"


@dataclass(frozen=True)
class Work:
    phase: Phase
    title: str
    items: tuple[Instrument, ...]
    # The last day to ask for.
    through: date
    # Whether that day is over. If not, the answer is kept but holds nothing.
    whole: bool = True


def plan(
    instruments: Iterable[Instrument],
    held: dict[Key, Held],
    *,
    session: date,
    mcx_day: date,
    evening_of: date | None,
    finish: bool,
    late: Iterable[Instrument] = (),
) -> list[Work]:
    """``session`` and ``mcx_day``: the last days that are over, for NSE and BSE and for MCX.

    ``evening_of``: today, while MCX still trades. ``finish``: no session follows tomorrow,
    so whatever is behind is asked. ``late``: contracts that expired before they were held.
    """
    items = list(instruments)
    indian = [i for i in items if i.segment != MCX_SEGMENT]
    mcx = [i for i in items if i.segment == MCX_SEGMENT]
    contracts = [i for i in indian if i.expiry is not None]
    nearest = _nearest(contracts, session)
    spots = sorted(_of(indian, INDEX_SEGMENT), key=_spot_rank)

    work = [
        _single(Phase.SPOTS, "indices", spots, session),
        *_expiring(Phase.EXPIRING, contracts, session),
    ]
    if evening_of is not None and evening_of > mcx_day:
        early = _sorted(i for i in mcx if i.expiry == evening_of)
        work.append(Work(Phase.MCX_EARLY, f"MCX {evening_of}", early, evening_of, False))
    work += _groups(Phase.LATE, late, None)
    work += _groups(
        Phase.NEAREST,
        (i for i in contracts if is_nightly(i) and i.expiry == nearest.get(_line(i))),
        session,
    )
    work.append(
        _single(Phase.FUTURES, "NSE and BSE", _sorted(i for i in contracts if i.is_future), session)
    )
    cash = sorted(_of(indian, CASH_SEGMENT), key=lambda i: (i.name, i.series))
    work.append(_single(Phase.CASH, "NSE", cash, session))
    later = [i for i in contracts if i.is_option and (i.exchange, i.name) in EVERY_EXPIRY]
    work += sorted(_groups(Phase.LATER, later, session), key=lambda w: w.items[0].expiry)
    work += _mcx(mcx, mcx_day)
    work += _rest([*contracts, *mcx], held, session, mcx_day, finish)
    return _once(work, held)


def first_day(held: Held, through: date, listed: date | None) -> date:
    """The first day to ask for. ``listed``: the first day it can have candles, if known.

    One request covers the whole window, so it starts as far back as that costs nothing: at
    the last candle held, or at the window's start for a contract that has none yet.
    """
    window = through - timedelta(days=WINDOW_DAYS - 1)
    if held.to is None or held.to >= window - DAY:
        first = max(held.last_day or window, window)
    elif held.last_day is None:
        first = held.to + DAY
    else:
        first = max(held.last_day, held.to - timedelta(days=OVERLAP_DAYS))
    return max(first, listed) if listed else first


def windows(first: date, last: date) -> list[tuple[date, date]]:
    found = []
    while first <= last:
        end = min(first + timedelta(days=WINDOW_DAYS - 1), last)
        found.append((first, end))
        first = end + DAY
    return found


def _once(work: Iterable[Work], held: dict[Key, Held]) -> list[Work]:
    """Each instrument in its first place alone, and only if it is behind."""
    taken: set[Key] = set()
    found = []
    for item in work:
        if not item.whole:
            found.append(item)
            continue
        due = []
        for one in item.items:
            key = key_of(one)
            to = held.get(key, NOTHING).to
            if key not in taken and (to is None or to < item.through):
                taken.add(key)
                due.append(one)
        found.append(Work(item.phase, item.title, tuple(due), item.through))
    return [item for item in found if item.items]


def _of(items: Iterable[Instrument], segment: str) -> list[Instrument]:
    return [i for i in items if i.segment == segment]


def _line(item: Instrument) -> tuple[str, str]:
    return item.exchange, item.name


def is_nightly(item: Instrument) -> bool:
    """Whether a chain file waits for it: all of NSE, and BSE's indices."""
    return item.is_option and (item.exchange != _BSE or item.kind == _INDEX_OPTIONS)


def _nearest(items: Iterable[Instrument], day: date) -> dict[tuple[str, str], date]:
    found: dict[tuple[str, str], date] = {}
    for item in items:
        if item.is_option and item.expiry >= day:
            line = _line(item)
            found[line] = min(found.get(line, item.expiry), item.expiry)
    return found


def _spot_rank(item: Instrument) -> tuple[int, str, str]:
    first = _FIRST_SPOTS.index(item.name) if item.name in _FIRST_SPOTS else len(_FIRST_SPOTS)
    return first, item.exchange, item.name


def _rank(item: Instrument) -> tuple[int, str, str]:
    """NIFTY and SENSEX, the other indices, NSE's stocks, then everything else."""
    if _line(item) in EVERY_EXPIRY:
        place = EVERY_EXPIRY.index(_line(item))
    elif item.kind == _INDEX_OPTIONS and item.segment != MCX_SEGMENT:
        place = len(EVERY_EXPIRY)
    else:
        place = len(EVERY_EXPIRY) + 1 + ("NSE", "BSE", "MCX").index(item.exchange)
    return place, item.exchange, item.name


def _sorted(items: Iterable[Instrument]) -> tuple[Instrument, ...]:
    return tuple(sorted(items, key=lambda i: (_rank(i), i.expiry, i.strike_paise, i.side)))


def _single(phase: Phase, title: str, items: Sequence[Instrument], through: date) -> Work:
    return Work(phase, title, tuple(items), through)


def _groups(phase: Phase, items: Iterable[Instrument], through: date | None) -> list[Work]:
    """One work for each underlying and expiry; to its own expiry when ``through`` is None."""
    lines: dict[tuple, list[Instrument]] = defaultdict(list)
    for item in _sorted(items):
        what = item.name if item.is_option else "futures"
        lines[(item.exchange, what, item.expiry)].append(item)
    return [
        Work(phase, f"{exchange} {what} {expiry}", tuple(found), through or expiry)
        for (exchange, what, expiry), found in lines.items()
    ]


def _expiring(phase: Phase, items: Iterable[Instrument], day: date) -> list[Work]:
    today = [i for i in items if i.expiry == day]
    futures = _groups(phase, (i for i in today if i.is_future), day)
    return futures + _groups(phase, (i for i in today if i.is_option), day)


def _mcx(items: list[Instrument], day: date) -> list[Work]:
    nearest = _nearest(items, day)
    futures = _sorted(i for i in items if i.is_future)
    options = (i for i in items if i.is_option and i.expiry == nearest.get(_line(i)))
    return [
        *_expiring(Phase.MCX, items, day),
        _single(Phase.MCX, "MCX futures", futures, day),
        *_groups(Phase.MCX, options, day),
    ]


def _rest(
    items: list[Instrument], held: dict[Key, Held], session: date, mcx_day: date, finish: bool
) -> list[Work]:
    def upto(work: Work) -> date:
        return min((held.get(key_of(i), NOTHING).to or date.min) for i in work.items)

    def is_soon(work: Work) -> bool:
        return work.items[0].expiry <= work.through + timedelta(days=SOON_DAYS)

    found = []
    for through, some in (
        (session, [i for i in items if i.segment != MCX_SEGMENT]),
        (mcx_day, [i for i in items if i.segment == MCX_SEGMENT]),
    ):
        found += _groups(Phase.REST, some, through)
    due = [
        work
        for work in found
        if finish or is_soon(work) or upto(work) <= work.through - timedelta(days=REST_DAYS)
    ]
    return sorted(
        due, key=lambda w: (not is_soon(w), upto(w), w.items[0].expiry, _rank(w.items[0]))
    )
