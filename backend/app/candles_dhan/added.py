"""A future's own candles, added to FYERS' files of the days on which it was live.

FYERS' files of a day lack the futures that were still live when it was asked. Dhan's answers
have them (``gaps``). From the job's first day on, when FYERS writes no more, they are added to
the ``FUTURES`` and the ``FNO`` file of each such day:

- only a contract the file does not hold, and only a day whose candles are its own;
- the file keeps every value it held, which is checked before it is replaced;
- its header then says ``fyers+dhan``, and a list on the disk names every contract and day.

What is not added stays an answer, and is named with the reason.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app.candles_dhan.book import Book
from app.candles_dhan.dayfile import (
    MIXED,
    SOURCE,
    CandleHeader,
    DayFileError,
    HeaderInstrument,
    candles_file,
    candles_header,
    holds_all,
    place_over,
    read_candles_file,
    with_more,
)
from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.given import by_day
from app.candles_dhan.instruments import MCX_SEGMENT, Instrument
from app.candles_dhan.ist import DAY
from app.candles_dhan.listing import listing_days
from app.candles_dhan.ranks import OTHER, SAME, same_share
from app.candles_dhan.shelf import FUTURES, WIDE, Shelf
from app.candles_dhan.store import STATE, Line, Store

# Every contract and day that is Dhan's in a file of FYERS' days.
FROM_DHAN = STATE / "futures-from-dhan.json"
# So long an evening's adding may take; the rest is added on the next evenings.
MOST_SECONDS = 20 * 60.0
_MCX = "MCX"
# FYERS' files of a day do not all come at once. One that is not there after a week will not
# come: made any earlier, with the futures alone, it would stand in the way of the whole one.
_NO_MORE_AFTER = timedelta(days=7)
# Each trades on every day of its exchange, so its file shows that the day was written.
_BUSIEST = {"NSE": "NIFTY", "BSE": "SENSEX", _MCX: "GOLD"}
# Two contracts never end a day at the same price with the same open interest and volume.
_SAME_VOLUME = 0.02
# A split changes price and volume, not their product. Two months differ by more than this.
_SAME_TURNOVER = 0.002

Entry = tuple[HeaderInstrument, np.ndarray]
# What Dhan gave for the futures of one underlying on one day, by symbol.
Futures = dict[str, tuple[Instrument, np.ndarray]]


@dataclass
class Added:
    # Files of FUTURES and FNO that gained a contract: folder, exchange and day.
    files: list[tuple[str, str, date]] = field(default_factory=list)
    # By symbol: the days added, and those that were not, each with the reason.
    days: dict[str, list[date]] = field(default_factory=lambda: defaultdict(list))
    refused: dict[str, dict[date, str]] = field(default_factory=lambda: defaultdict(dict))
    # Of those, the ones that were refused for what their candles are, and not for now.
    never: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))
    is_cut_short: bool = False


class Adding:
    def __init__(
        self,
        store: Store,
        shelf: Shelf,
        book: Book,
        since: date,
    ) -> None:
        self._store = store
        self._shelf = shelf
        self._book = book
        self._before = since - DAY
        self._session = since
        self._expiries: dict[str, set[date]] = {}
        self.result = Added()

    def add(
        self,
        session: date,
        *,
        clock: Callable[[], float] = time.time,
        until: float | None = None,
    ) -> Added:
        """Add what the answers hold and the files lack, for the days before the first.
        ``session``: the last day that is over. NSE and BSE come before MCX, whose futures go
        back a year."""
        self._session = session
        ends = min(clock() + MOST_SECONDS, until or math.inf)
        for line in sorted(self._store.lines(), key=lambda line: line.segment == MCX_SEGMENT):
            if line.first > self._before:
                continue
            chosen = [
                (day, given, own)
                for day, given in self._lacking(line)
                if (own := self._own(day, given))
            ]
            # The list first: a file must not hold what no list says is Dhan's.
            self._write_down((day, own) for day, _, own in chosen)
            for day, given, own in chosen:
                if clock() >= ends:
                    self.result.is_cut_short = True
                    return self.result
                self._add_day(day, given, own)
        return self.result

    # --- what is lacking ------------------------------------------------------------------

    def _lacking(self, line: Line) -> list[tuple[date, Futures]]:
        """By day: every future Dhan gave candles for, if a file lacks one of them."""
        given: dict[date, Futures] = defaultdict(dict)
        for key in self._store.unfiled(line.segment, line.name):
            item = self._book.form(key, line.last)
            if item is None or not item.is_future:
                continue
            rows = self._store.rows_of(key, line.first, self._before)
            for day, mine in by_day(rows):
                form = self._book.form(key, day)
                given[day][self._book.entry(form).symbol] = form, mine
        return [(day, some) for day, some in sorted(given.items()) if self._is_lacking(day, some)]

    def _is_lacking(self, day: date, some: Futures) -> bool:
        item, _ = next(iter(some.values()))
        return any(symbol not in self._names(self._book.home(item, day)) for symbol in some)

    def _names(self, path: Path) -> frozenset[str]:
        try:
            return self._shelf.names(path)[1]
        except DayFileError:
            return frozenset()

    # --- one day of an underlying -----------------------------------------------------------

    def _paths(self, day: date, item: Instrument) -> tuple[tuple[str, Path], tuple[str, Path]]:
        """The wide file is the last to be written: a contract that is in it is done."""
        futures = self._shelf.path(FUTURES, item.exchange, item.name, day)
        return (FUTURES, futures), (WIDE, self._book.home(item, day))

    def _own(self, day: date, given: Futures) -> dict[str, Entry]:
        """What may be added that day. The rest is refused with a reason."""
        item, _ = next(iter(given.values()))
        paths = self._paths(day, item)
        lacking = given.keys() - self._names(paths[-1][1])
        try:
            if not all(self._may_write(folder, path, item, day) for folder, path in paths):
                return self._refuse(lacking, day, "no file of FYERS for that day yet")
            for _, path in paths:
                if path.is_file() and candles_header(path).period != f"{day}":
                    raise DayFileError("holds another day")
            others = self._others(paths, given)
        except (DayFileError, OSError) as exc:
            return self._refuse(lacking, day, f"its file: {exc}")
        own: dict[str, Entry] = {}
        for symbol in sorted(lacking):
            one, rows = given[symbol]
            if why := self._why_not(one, day, rows, others):
                self._refuse([symbol], day, why)
                self.result.never[symbol].add(day)
            else:
                own[symbol] = self._book.entry(one), rows
        return own

    def _refuse(self, symbols: Iterable[str], day: date, why: str) -> dict[str, Entry]:
        for symbol in symbols:
            self.result.refused[symbol][day] = why
        return {}

    def _others(self, paths: Iterable[tuple[str, Path]], given: Futures) -> dict[str, np.ndarray]:
        """Every future's candles of the day, by symbol: the files' word, else Dhan's own."""
        found = {symbol: rows for symbol, (_, rows) in given.items()}
        for _, path in paths:
            held = self._shelf.read(path)[1] if path.is_file() else {}
            futures = {s: rows for s, (entry, rows) in held.items() if entry.kind == "future"}
            if futures:
                return found | futures
        return found

    def _why_not(
        self, item: Instrument, day: date, rows: np.ndarray, others: dict[str, np.ndarray]
    ) -> str | None:
        """Why the candles may not be the contract's own; ``None`` if nothing says so."""
        if item.exchange != _MCX:
            born = listing_days(self._known_expiries(item)).get(item.expiry)
            if born is not None and day <= born:
                return "before it was listed"
        mine = self._book.entry(item).symbol
        for symbol, theirs in others.items():
            if symbol == mine:
                continue
            share = same_share(rows, theirs)
            if (share is not None and share >= SAME) or _is_same_day(rows, theirs):
                return f"the candles of {symbol}"
            if share is not None and share > OTHER:
                return f"not clearly other than those of {symbol}"
            if share is None and _may_be_thin_copy(rows, theirs):
                return f"too few trades to tell from {symbol}"
        return None

    def _known_expiries(self, item: Instrument) -> set[date]:
        """The futures' expiries of an exchange, past ones from the files of its busiest."""
        if item.exchange not in self._expiries:
            found: set[date] = set()
            days = self._store.market_days(item.segment)
            for day in (day for day in days if day <= self._before):
                path = self._shelf.path(FUTURES, item.exchange, _BUSIEST[item.exchange], day)
                with suppress(DayFileError):  # a damaged file costs its day, not the evening
                    if path.is_file():
                        listed = candles_header(path).instruments
                        found |= {date.fromisoformat(entry.expiry) for entry in listed}
            self._expiries[item.exchange] = found
        line = (item.exchange, item.name)
        return self._expiries[item.exchange] | set(self._store.expiries(*line, {item.kind}))

    # --- into the files ---------------------------------------------------------------------

    def _add_day(self, day: date, given: Futures, own: dict[str, Entry]) -> None:
        item, _ = next(iter(given.values()))
        try:
            for folder, path in self._paths(day, item):
                held = self._names(path)
                more = [one for symbol, one in own.items() if symbol not in held]
                if more:
                    self._put(folder, path, item, day, more)
                    self.result.files.append((folder, item.exchange, day))
        except (DayFileError, OSError) as exc:
            self._refuse(own, day, f"its file: {exc}")
            return
        for symbol in own:
            self.result.days[symbol].append(day)

    def _may_write(self, folder: str, path: Path, item: Instrument, day: date) -> bool:
        """An underlying none of whose contracts FYERS had that day has no file. One is made,
        but only when FYERS wrote the day and will add no more to it."""
        if path.is_file():
            return True
        busiest = self._shelf.path(folder, item.exchange, _BUSIEST[item.exchange], day)
        return day < self._session - _NO_MORE_AFTER and busiest.is_file()

    def _put(self, folder: str, path: Path, item: Instrument, day: date, more: list[Entry]) -> None:
        if not path.is_file():
            ordered = sorted(
                more, key=lambda one: one[0].symbol if folder == WIDE else one[0].expiry
            )
            entries = tuple(entry for entry, _ in ordered)
            header = CandleHeader(f"{day}", folder, item.exchange, item.name, SOURCE, entries)
            is_there = self._shelf.put(path, candles_file(header, [rows for _, rows in ordered]))
        else:
            seen, before = path.stat(), path.read_bytes()
            source = SOURCE if self._shelf.names(path)[0] == SOURCE else MIXED
            after = with_more(before, more, source)
            if not holds_all(after, before) or not _has(after, more):
                raise DayFileError("it would not keep every value")
            self._shelf.forget(path)
            is_there = place_over(path, after, seen)
        if not is_there:
            raise DayFileError("another program wrote it just now")

    def _write_down(self, chosen: Iterable[tuple[date, dict[str, Entry]]]) -> None:
        found: dict[str, set[str]] = defaultdict(set)
        for day, own in chosen:
            for symbol in own:
                found[symbol].add(f"{day}")
        if found:
            path = self._store.root / FROM_DHAN
            known = read_json(path) or {}
            added = {
                symbol: sorted({*known.get(symbol, ()), *days}) for symbol, days in found.items()
            }
            write_json(path, dict(sorted((known | added).items())))


def _has(data: bytes, more: Iterable[Entry]) -> bool:
    header, rows = read_candles_file(data)
    held = dict(zip(header.instruments, rows, strict=True))
    return all(entry in held and np.array_equal(held[entry], given) for entry, given in more)


def _may_be_thin_copy(ours: np.ndarray, theirs: np.ndarray) -> bool:
    """With a few trades a day any two contracts match by some factor. A copy has the same
    turnover as well."""
    if (same_share(ours, theirs, least=1) or 0) < SAME:
        return False
    a, b = (float(np.sum(rows["close"] * rows["volume"].astype(float))) for rows in (ours, theirs))
    return abs(a - b) <= _SAME_TURNOVER * max(a, b)


def _is_same_day(ours: np.ndarray, theirs: np.ndarray) -> bool:
    """The same day in sum, where the two sources put a trade in one minute or the next."""
    if not len(ours) or not len(theirs):
        return False
    a, b = int(ours["volume"].sum()), int(theirs["volume"].sum())
    last, other = ours[-1], theirs[-1]
    return (
        a > 0
        and abs(a - b) <= _SAME_VOLUME * max(a, b)
        and last["oi"] > 0
        and last["oi"] == other["oi"]
        and last["close"] == other["close"]
    )
