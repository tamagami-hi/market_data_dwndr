"""The day files, built from the answers of the session and from what is filed already.

``INDEX``, ``CHAIN``, ``FUTURES``, ``EQUITY`` and ``EXPIRY`` are each written once everything
they hold has been answered for their day, and only if their name is free. A file of this
job's own is written again when a later answer gave its day differently. ``FNO`` takes every
contract as it comes (see ``filing``).
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from app.candles_dhan.book import Book
from app.candles_dhan.chain import Axis, Leg, axis_of
from app.candles_dhan.dayfile import (
    SOURCE,
    TIMEFRAME,
    CandleHeader,
    ChainHeader,
    candles_file,
    chain_file,
)
from app.candles_dhan.files import write_json
from app.candles_dhan.filing import Filing
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, MCX_SEGMENT, Instrument
from app.candles_dhan.ist import days_between
from app.candles_dhan.names import VIX, cash_symbol, index_names, spot_index
from app.candles_dhan.order import EVERY_EXPIRY, is_nightly
from app.candles_dhan.shelf import CHAIN, EQUITY, EXPIRY, FUTURES, INDEX_FOLDER, Shelf
from app.candles_dhan.store import NOTHING, Held, Key, Store, key_of

logger = logging.getLogger(__name__)

CHANGED_FILE = "candles.changed.json"
# How many days back a session looks for files that are still missing.
LOOK_BACK_DAYS = 10
# An instrument that failed on so many sessions no longer holds a file up.
GIVEN_UP_AFTER = 3
_NIFTY = ("NSE", "NIFTY")
_VIX = ("NSE", "INDIA VIX")
_CASH_EXCHANGE = "NSE"
_MCX = "MCX"
_SCANNED = frozenset({INDEX_FOLDER, CHAIN, FUTURES, EQUITY})

Line = tuple[str, str]


@dataclass
class _Day:
    """What was listed on one market day."""

    day: date
    # Instruments whose candles of the day were given differently since.
    changed: set[Key]
    spots: dict[Line, Instrument] = field(default_factory=dict)
    cash: list[Instrument] = field(default_factory=list)
    futures: dict[Line, list[Instrument]] = field(default_factory=lambda: defaultdict(list))
    options: dict[Line, dict[date, list[Instrument]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(list))
    )


@dataclass(frozen=True)
class Placed:
    """One file written: its folder, exchange and day."""

    folder: str
    exchange: str
    day: date


class DayBuilder:
    def __init__(
        self,
        store: Store,
        out: Path,
        *,
        since: date | None,
        source: str = SOURCE,
        keep_answers: bool = False,
        only: Callable[[Instrument], bool] | None = None,
        clock: Callable[[], float] = time.time,
        say: Callable[[str], None] = logger.info,
    ) -> None:
        """``since``: the first day to write, or ``None`` to write and remove nothing.
        ``keep_answers``: the trial's way, so that nothing is removed once it is filed.
        ``only``: the instruments a small trial asks for; its files hold no others."""
        self._store = store
        self._since = since
        self._keep_answers = keep_answers
        self._only = only or (lambda item: True)
        self._clock = clock
        self._say = say
        self._shelf = Shelf(out, source)
        self._book = Book(store, self._shelf)
        self._held: dict[Key, Held] = {}
        self._complete: set[tuple[str, date]] = set()
        self.placed: list[Placed] = []
        # Files that wait for an answer, in the operator's words.
        self.waiting: list[str] = []

    def build(self, session: date, mcx_day: date, *, back: int = LOOK_BACK_DAYS) -> None:
        """Write every file that is due up to ``session``, and MCX's up to ``mcx_day``."""
        self.placed, self.waiting = [], []
        if self._since is None:
            return
        revised = self._store.changed()
        changed: dict[date, set[Key]] = defaultdict(set)
        for item, day in revised:
            changed[day].add(key_of(item))
        self._held = self._store.held_all()
        self._book.begin()
        for write, last in ((self._build_day, session), (self._build_mcx_day, mcx_day)):
            for day in days_between(max(self._since, last - timedelta(days=back)), last):
                if (write.__name__, day) in self._complete and day not in changed:
                    continue
                waiting = len(self.waiting)
                has_market = write(day, changed.get(day, set()))
                if has_market and len(self.waiting) == waiting:
                    self._complete.add((write.__name__, day))
        self._store.settle_changed(revised)
        self._mark()

    def settle(self, session: date, mcx_day: date) -> list[str]:
        """File every contract, then remove the answers that are filed. What stays is said."""
        if self._since is None:
            return []
        self._book.begin()
        filing = Filing(self._store, self._shelf, self._book, self._since, candles_file)
        written = filing.widen()
        self._say(f"{written} FNO files written")
        return [] if self._keep_answers else filing.clear()

    def rows(self, item: Instrument, day: date) -> np.ndarray:
        """An instrument's candles of a day, still an answer or filed."""
        return self._book.rows(item, day)

    # --- a day ------------------------------------------------------------------------------

    def _build_day(self, day: date, changed: set[Key]) -> bool:
        listed = self._listed(day, changed)
        nifty = listed.spots.get(_NIFTY)
        if nifty is None or not len(self._book.rows(nifty, day)):
            return False  # no market that day, or Dhan does not have it yet
        for spot in listed.spots.values():
            if spot.segment == INDEX_SEGMENT and (spot.exchange, spot.name) in index_names():
                name = index_names()[(spot.exchange, spot.name)].name
                self._write_candles(listed, INDEX_FOLDER, (spot.exchange, name), [spot])
        cash = sorted(listed.cash, key=cash_symbol)
        self._write_candles(listed, EQUITY, (_CASH_EXCHANGE, ""), cash)
        for line, items in sorted(listed.futures.items()):
            self._write_futures(listed, line, items)
        for line, expiries in sorted(listed.options.items()):
            self._write_chains(listed, line, expiries)
        return True

    def _build_mcx_day(self, day: date, changed: set[Key]) -> bool:
        listed = _Day(day, changed)
        for item in filter(self._only, self._store.instruments(day, MCX_SEGMENT)):
            if item.is_future:
                listed.futures[(item.exchange, item.name)].append(item)
        for line, items in sorted(listed.futures.items()):
            self._write_candles(listed, FUTURES, line, _by_expiry(items))
        return bool(listed.futures)

    def _listed(self, day: date, changed: set[Key]) -> _Day:
        listed = _Day(day, changed)
        for item in filter(self._only, self._store.instruments(day)):
            line = (item.exchange, item.name)
            if item.segment == INDEX_SEGMENT:
                listed.spots[line] = item
            elif item.segment == CASH_SEGMENT:
                listed.cash.append(item)
                listed.spots.setdefault((CASH_SEGMENT, item.name), item)
            elif item.segment == MCX_SEGMENT:
                continue
            elif item.is_future:
                listed.futures[line].append(item)
            elif is_nightly(item):
                listed.options[line][item.expiry].append(item)
        return listed

    # --- the files ----------------------------------------------------------------------------

    def _write_candles(
        self, listed: _Day, folder: str, line: Line, items: Sequence[Instrument]
    ) -> None:
        """One file of ``items`` in their order: those that traded that day."""
        exchange, name = line
        path = self._shelf.path(folder, exchange, name, listed.day)
        if not self._is_due(path, listed, items):
            return
        found = [(self._book.entry(item), self._book.rows(item, listed.day)) for item in items]
        traded = [(entry, rows) for entry, rows in found if len(rows)]
        if traded:
            header = CandleHeader(
                listed.day.isoformat(),
                folder,
                exchange,
                name,
                self._shelf.source,
                tuple(entry for entry, _ in traded),
            )
            data = candles_file(header, [rows for _, rows in traded])
            self._put(folder, exchange, path, listed.day, data)

    def _write_futures(self, listed: _Day, line: Line, items: list[Instrument]) -> None:
        since = _listing_days(self._store.expiries(*line, {item.kind for item in items}))
        own = [i for i in items if i.expiry in since and listed.day > since[i.expiry]]
        self._write_candles(listed, FUTURES, line, _by_expiry(own))

    def _write_chains(
        self, listed: _Day, line: Line, expiries: dict[date, list[Instrument]]
    ) -> None:
        exchange, name = line
        spot = self._spot_of(listed, line)
        if spot is None:
            return
        nearest, *later = sorted(expiries)
        path = self._shelf.path(CHAIN, exchange, name, listed.day)
        self._write_chain(listed, CHAIN, path, spot, expiries[nearest])
        for expiry in later if line in EVERY_EXPIRY else ():
            path = self._shelf.expiry_path(exchange, name, listed.day, expiry)
            self._write_chain(listed, EXPIRY, path, spot, expiries[expiry])

    def _write_chain(
        self,
        listed: _Day,
        folder: str,
        path: Path,
        spot: Instrument,
        items: Sequence[Instrument],
    ) -> None:
        vix = listed.spots.get(_VIX)
        if vix is None or not self._is_due(path, listed, [spot, vix, *items]):
            return
        prices = self._book.rows(spot, listed.day)
        axis = self._axis(listed.day, prices, items)
        if axis is None or (folder == EXPIRY and not axis.has_candles):
            return
        first = items[0]
        header = ChainHeader(
            listed.day.isoformat(),
            first.exchange,
            first.name,
            first.expiry.isoformat(),
            self._shelf.source,
            self._book.entry(spot).symbol,
            VIX,
            axis.atm,
        )
        money = (prices, self._book.rows(vix, listed.day))
        data = chain_file(header, *money, axis.calls, axis.strikes, axis.puts)
        self._put(folder, first.exchange, path, listed.day, data)

    def _axis(self, day: date, prices: np.ndarray, items: Iterable[Instrument]) -> Axis | None:
        if not len(prices):
            return None
        legs = [
            Leg(
                item.strike_paise,
                item.side,
                self._held.get(key_of(item), NOTHING).first_stamp,
                self._book.rows(item, day),
            )
            for item in items
        ]
        return axis_of(prices, legs)

    # --- small parts ----------------------------------------------------------------------------

    def _spot_of(self, listed: _Day, line: Line) -> Instrument | None:
        exchange, name = line
        index = (exchange, spot_index(exchange, name))
        if index in listed.spots:
            return listed.spots[index] if index in index_names() else None
        return listed.spots.get((CASH_SEGMENT, name))

    def _is_due(self, path: Path, listed: _Day, items: Sequence[Instrument]) -> bool:
        """Whether to write ``path`` now: it is missing or revised, and nothing is awaited."""
        if path.exists() and not any(key_of(i) in listed.changed for i in items):
            return False
        awaited = [item for item in items if not self._is_answered(item, listed.day)]
        if awaited:
            self.waiting.append(f"{self._shelf.title(path)}: {len(awaited)} not answered")
        return not awaited

    def _is_answered(self, item: Instrument, day: date) -> bool:
        to = self._held.get(key_of(item), NOTHING).to
        if to is not None and to >= day:
            return True
        if item.expiry == day and item.is_option and self._store.is_rescued(item):
            return True
        return self._store.failures(item) >= GIVEN_UP_AFTER

    def _put(self, folder: str, exchange: str, path: Path, day: date, data: bytes) -> None:
        if self._shelf.put(path, data):
            self.placed.append(Placed(folder, exchange, day))

    def _mark(self) -> None:
        """Rewrite the mark that makes StrategySpace scan, if it has something to find."""
        found = [p for p in self.placed if p.folder in _SCANNED and p.exchange != _MCX]
        if not found:
            return
        write_json(
            self._shelf.out / CHANGED_FILE,
            {
                "by": SOURCE,
                "written_at": datetime.fromtimestamp(self._clock(), UTC).isoformat(),
                "step": TIMEFRAME,
                "segments": sorted({one.folder for one in found}),
                "from": min(one.day for one in found).isoformat(),
                "to": max(one.day for one in found).isoformat(),
                "files": len(found),
            },
        )


def _by_expiry(items: Iterable[Instrument]) -> list[Instrument]:
    return sorted(items, key=lambda i: i.expiry)


def _listing_days(expiries: Iterable[date]) -> dict[date, date]:
    """For the last expiry of each month, the day after which its future is its own.

    A future is listed three months ahead, when the month before the first of them expires.
    FYERS' rule (``tools/fyers/chain.listings``): older candles under it are another's.
    """
    monthly = {(day.year, day.month): day for day in sorted(expiries)}
    found = {}
    for expiry in monthly.values():
        before = [_month_back(expiry, count) for count in (3, 2, 1)]
        gaps = [month for month in before if month not in monthly]
        opened = date(*gaps[-1], 1) - timedelta(days=1) if gaps else None
        found[expiry] = opened or monthly[before[0]]
    return found


def _month_back(day: date, count: int) -> tuple[int, int]:
    index = day.year * 12 + day.month - 1 - count
    return index // 12, index % 12 + 1
