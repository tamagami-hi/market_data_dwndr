"""The day files, built from the store.

A file is written once everything it holds has been answered for its day, and only if its
name is free. Only a file this job wrote itself is ever written again: when a later answer
gave a day's candles differently.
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

from app.candles_dhan.chain import Axis, Leg, axis_of
from app.candles_dhan.dayfile import (
    SOURCE,
    SUFFIX,
    TIMEFRAME,
    CandleHeader,
    ChainHeader,
    HeaderInstrument,
    candles_file,
    chain_file,
    place_new,
    place_own,
)
from app.candles_dhan.files import write_json
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, MCX_SEGMENT, Instrument
from app.candles_dhan.ist import days_between
from app.candles_dhan.names import (
    VIX,
    cash_symbol,
    folder_name,
    future_symbol,
    index_names,
    spot_index,
)
from app.candles_dhan.order import EVERY_EXPIRY, is_nightly
from app.candles_dhan.rolling import strikes_of
from app.candles_dhan.store import NOTHING, Held, Key, Store, key_of

logger = logging.getLogger(__name__)

CHANGED_FILE = "candles.changed.json"
# How many days back a session looks for files that are still missing.
LOOK_BACK_DAYS = 10
# An instrument that failed on so many sessions no longer holds a file up.
GIVEN_UP_AFTER = 3
_NIFTY = ("NSE", "NIFTY")
_VIX = ("NSE", "INDIA VIX")
_EXPIRY = "EXPIRY"
_CASH_EXCHANGE = "NSE"


@dataclass
class _Day:
    """One market day: what was listed, and what of it is held."""

    day: date
    spots: dict[tuple[str, str], Instrument]
    cash: list[Instrument]
    futures: dict[tuple[str, str], list[Instrument]]
    options: dict[tuple[str, str], dict[date, list[Instrument]]]
    changed: set[Key]


@dataclass
class Written:
    files: list[tuple[str, date]] = field(default_factory=list)

    @property
    def scanned(self) -> list[tuple[str, date]]:
        """Those StrategySpace's scan looks at: every folder but EXPIRY."""
        return [one for one in self.files if one[0] != _EXPIRY]


class DayBuilder:
    def __init__(
        self,
        store: Store,
        out: Path,
        *,
        since: date | None,
        source: str = SOURCE,
        clock: Callable[[], float] = time.time,
        say: Callable[[str], None] = logger.info,
    ) -> None:
        """``since``: the first day to write, or ``None`` to write nothing at all."""
        self._store = store
        self._out = out
        self._since = since
        self._source = source
        self._clock = clock
        self._say = say
        self._held: dict[Key, Held] = {}
        self._settled: set[date] = set()
        self._written = Written()
        self._unnamed: set[str] = set()
        # Files that wait for an answer, in the operator's words.
        self.waiting: list[str] = []

    def build(self, session: date, mcx_day: date, *, back: int = LOOK_BACK_DAYS) -> Written:
        """Write every file that is due up to ``session``."""
        self._written, self.waiting = Written(), []
        if self._since is None:
            return self._written
        changed: dict[date, set[Key]] = defaultdict(set)
        revised = self._store.changed()
        for item, day in revised:
            changed[day].add(key_of(item))
        self._held = self._store.held_all()
        first = max(self._since, session - timedelta(days=back))
        for day in days_between(first, session):
            if day not in self._settled or day in changed:
                self._build_day(day, changed.get(day, set()))
        self._store.settle_changed([one for one in revised if one[1] <= session])
        self._mark()
        return self._written

    # --- a day ------------------------------------------------------------------------------

    def _build_day(self, day: date, changed: set[Key]) -> None:
        before = len(self.waiting)
        listed = self._listed(day, changed)
        nifty = listed.spots.get(_NIFTY)
        if nifty is None or not len(self._store.rows(nifty, day, day)):
            return  # no market that day, or Dhan does not have it yet
        for spot in listed.spots.values():
            if spot.segment == INDEX_SEGMENT:
                self._write_index(listed, spot)
        self._write_equity(listed)
        for line, items in sorted(listed.futures.items()):
            self._write_futures(listed, line, items)
        for line, expiries in sorted(listed.options.items()):
            self._write_chains(listed, line, expiries)
        if len(self.waiting) == before:
            self._settled.add(day)

    def _listed(self, day: date, changed: set[Key]) -> _Day:
        spots, cash = {}, []
        futures: dict[tuple[str, str], list[Instrument]] = defaultdict(list)
        options: dict[tuple[str, str], dict[date, list[Instrument]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for item in self._store.instruments(day):
            line = (item.exchange, item.name)
            if item.segment == INDEX_SEGMENT:
                spots[line] = item
            elif item.segment == CASH_SEGMENT:
                cash.append(item)
                spots.setdefault((CASH_SEGMENT, item.name), item)
            elif item.segment == MCX_SEGMENT:
                continue
            elif item.is_future:
                futures[line].append(item)
            elif is_nightly(item):
                options[line][item.expiry].append(item)
        return _Day(day, spots, cash, futures, options, changed)

    # --- the files ----------------------------------------------------------------------------

    def _write_index(self, listed: _Day, item: Instrument) -> None:
        named = index_names().get((item.exchange, item.name))
        if named is None:
            if item.name not in self._unnamed:
                self._unnamed.add(item.name)
                self._say(f"index {item.exchange} {item.name} has no spelling; kept raw alone")
            return
        path = self._path("INDEX", item.exchange, named.name, listed.day)
        if not self._is_due(path, listed, [item]):
            return
        header = self._header(
            listed.day,
            "INDEX",
            item.exchange,
            named.name,
            [HeaderInstrument(named.symbol, "index")],
        )
        self._write_candles(path, listed, header, [item])

    def _write_equity(self, listed: _Day) -> None:
        path = self._path("EQUITY", _CASH_EXCHANGE, "", listed.day)
        if not self._is_due(path, listed, listed.cash):
            return
        items = sorted(listed.cash, key=cash_symbol)
        rows = [self._rows(item, listed.day) for item in items]
        traded = [(item, found) for item, found in zip(items, rows, strict=True) if len(found)]
        if traded:
            header = self._header(
                listed.day,
                "EQUITY",
                _CASH_EXCHANGE,
                "",
                [HeaderInstrument(cash_symbol(item), "equity") for item, _ in traded],
            )
            self._place("EQUITY", path, listed, candles_file(header, [f for _, f in traded]))

    def _write_futures(self, listed: _Day, line: tuple[str, str], items: list[Instrument]) -> None:
        exchange, name = line
        path = self._path("FUTURES", exchange, name, listed.day)
        if not self._is_due(path, listed, items):
            return
        monthly = _listing_days(self._store.expiries(exchange, name, _kinds(items)))
        own = [i for i in items if i.expiry in monthly and listed.day > monthly[i.expiry]]
        found = [(item, self._rows(item, listed.day)) for item in _by_expiry(own, line)]
        traded = [(item, rows) for item, rows in found if len(rows)]
        if traded:
            instruments = [
                HeaderInstrument(
                    future_symbol(exchange, name, item.expiry), "future", item.expiry.isoformat()
                )
                for item, _ in traded
            ]
            header = self._header(listed.day, "FUTURES", exchange, name, instruments)
            self._place("FUTURES", path, listed, candles_file(header, [r for _, r in traded]))

    def _write_chains(
        self, listed: _Day, line: tuple[str, str], expiries: dict[date, list[Instrument]]
    ) -> None:
        exchange, name = line
        found = self._spot_of(listed, line)
        if found is None:
            return
        spot, symbol = found
        nearest, *later = sorted(expiries)
        path = self._path("CHAIN", exchange, name, listed.day)
        self._write_chain("CHAIN", path, listed, spot, symbol, expiries[nearest])
        if line in EVERY_EXPIRY:
            for expiry in later:
                folder = self._path(_EXPIRY, exchange, name, listed.day)
                path = folder.with_name(str(listed.day)) / f"{expiry}{SUFFIX}"
                self._write_chain(_EXPIRY, path, listed, spot, symbol, expiries[expiry])

    def _write_chain(
        self,
        segment: str,
        path: Path,
        listed: _Day,
        spot: Instrument,
        symbol: str,
        items: Sequence[Instrument],
    ) -> None:
        vix = listed.spots.get(_VIX)
        if vix is None or not self._is_due(path, listed, [spot, vix, *items]):
            return
        axis = self._axis(listed.day, spot, items)
        if axis is None or (segment == _EXPIRY and not axis.has_candles):
            return
        first = items[0]
        header = ChainHeader(
            listed.day.isoformat(),
            first.exchange,
            first.name,
            first.expiry.isoformat(),
            self._source,
            symbol,
            VIX,
            axis.atm,
        )
        data = chain_file(
            header,
            self._rows(spot, listed.day),
            self._rows(vix, listed.day),
            axis.calls,
            axis.strikes,
            axis.puts,
        )
        self._place(segment, path, listed, data)

    def _axis(self, day: date, spot: Instrument, items: Sequence[Instrument]) -> Axis | None:
        prices = self._rows(spot, day)
        if not len(prices):
            return None
        rescued = self._rescued(items[0], day)
        legs = []
        for item in items:
            rows = self._rows(item, day)
            if not len(rows):
                rows = rescued.get((item.strike_paise, item.side), rows)
            first = self._held.get(key_of(item), NOTHING).first_stamp
            legs.append(Leg(item.strike_paise, item.side, first, rows))
        return axis_of(prices, legs)

    def _rescued(self, item: Instrument, day: date) -> dict[tuple[int, str], np.ndarray]:
        """The fallback's candles of an expiry's last day, if that is where they come from."""
        if item.expiry != day or not self._store.is_rescued(item):
            return {}
        records = self._store.rolling(item.segment, item.name, day)
        return strikes_of((record.reply.text for record in records), day).rows

    # --- small parts ----------------------------------------------------------------------------

    def _spot_of(self, listed: _Day, line: tuple[str, str]) -> tuple[Instrument, str] | None:
        exchange, name = line
        spot_name = spot_index(exchange, name)
        spot = listed.spots.get((exchange, spot_name))
        if spot is not None:
            named = index_names().get((exchange, spot_name))
            return (spot, named.symbol) if named else None
        stock = listed.spots.get((CASH_SEGMENT, name))
        return (stock, cash_symbol(stock)) if stock else None

    def _is_due(self, path: Path, listed: _Day, items: Sequence[Instrument]) -> bool:
        """Whether to write ``path`` now: it is missing or revised, and nothing is awaited."""
        if path.exists() and not any(key_of(i) in listed.changed for i in items):
            return False
        awaited = [item for item in items if not self._is_answered(item, listed.day)]
        if awaited:
            place = path.relative_to(self._out / TIMEFRAME).as_posix().removesuffix(SUFFIX)
            self.waiting.append(f"{place.replace('/', ' ')}: {len(awaited)} not answered")
        return not awaited

    def _is_answered(self, item: Instrument, day: date) -> bool:
        to = self._held.get(key_of(item), NOTHING).to
        if to is not None and to >= day:
            return True
        if item.expiry == day and item.is_option and self._store.is_rescued(item):
            return True
        return self._store.failures(item) >= GIVEN_UP_AFTER

    def _rows(self, item: Instrument, day: date) -> np.ndarray:
        return self._store.rows(item, day, day)

    def _header(
        self, day: date, segment: str, exchange: str, name: str, items: list[HeaderInstrument]
    ) -> CandleHeader:
        return CandleHeader(day.isoformat(), segment, exchange, name, self._source, tuple(items))

    def _write_candles(
        self, path: Path, listed: _Day, header: CandleHeader, items: Sequence[Instrument]
    ) -> None:
        rows = [self._rows(item, listed.day) for item in items]
        if any(len(found) for found in rows):
            self._place(header.segment, path, listed, candles_file(header, rows))

    def _path(self, segment: str, exchange: str, name: str, day: date) -> Path:
        folder = self._out / TIMEFRAME / segment / exchange
        if name:
            folder /= folder_name(name)
        return folder / f"{day:%Y}" / f"{day}{SUFFIX}"

    def _place(self, segment: str, path: Path, listed: _Day, data: bytes) -> None:
        if place_new(path, data) or place_own(path, data):
            self._written.files.append((segment, listed.day))

    def _mark(self) -> None:
        """Rewrite the mark that makes StrategySpace scan, if it has something to find."""
        found = self._written.scanned
        if not found:
            return
        days = [day for _, day in found]
        write_json(
            self._out / CHANGED_FILE,
            {
                "by": SOURCE,
                "written_at": datetime.fromtimestamp(self._clock(), UTC).isoformat(),
                "step": TIMEFRAME,
                "segments": sorted({segment for segment, _ in found}),
                "from": min(days).isoformat(),
                "to": max(days).isoformat(),
                "files": len(found),
            },
        )


def _by_expiry(items: Iterable[Instrument], line: tuple[str, str]) -> list[Instrument]:
    return sorted(items, key=lambda i: (i.expiry, future_symbol(*line, i.expiry)))


def _kinds(items: Iterable[Instrument]) -> set[str]:
    return {item.kind for item in items}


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
