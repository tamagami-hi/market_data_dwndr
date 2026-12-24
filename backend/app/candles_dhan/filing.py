"""Where every answer ends: in a file that holds it, read back, and only then removed.

``FNO`` holds every contract of an underlying on a day. Its contracts are not all asked on
the same evening, so a file gains the later ones by a merge: a minute that is in the file
stays, and a later answer may correct it.

An answer is removed only if each of its candles was found in a file. The check starts from
the candles, not from the lists, so a candle no list accounts for is found missing too.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app.candles_dhan.book import Book
from app.candles_dhan.catalogue import Key
from app.candles_dhan.dayfile import CandleHeader, DayFileError, HeaderInstrument
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, Instrument
from app.candles_dhan.ist import DAY_SECONDS, OFFSET_SECONDS, ist_day
from app.candles_dhan.rolling import strikes_of
from app.candles_dhan.shelf import WIDE, Shelf
from app.candles_dhan.store import ASIDE, Line, Store, Unserved, merged

# So many days of an underlying's contracts are held in memory at once.
DAYS_AT_ONCE = 3
# Answers that are still in no file after this are set aside.
ASIDE_AFTER_DAYS = 14
_EXAMPLES = 8

Entry = tuple[HeaderInstrument, np.ndarray]


class Filing:
    def __init__(
        self,
        store: Store,
        shelf: Shelf,
        book: Book,
        since: date,
        write: Callable[[CandleHeader, list[np.ndarray]], bytes],
    ) -> None:
        """``write`` makes a file's bytes (``dayfile.candles_file``)."""
        self._store = store
        self._shelf = shelf
        self._book = book
        self._since = since
        self._write = write
        self.written = 0
        self.notes: list[str] = []

    # --- into the files ------------------------------------------------------------------

    def widen(self) -> None:
        """Merge every unfiled contract into its underlying's file of each day."""
        for line in self._store.lines():
            first = max(line.first, self._since)
            while first <= line.last:
                last = min(first + timedelta(days=DAYS_AT_ONCE - 1), line.last)
                self._widen(line, first, last)
                first = last + timedelta(days=1)

    def _widen(self, line: Line, first: date, last: date) -> None:
        places: dict[tuple[date, str, str], dict[str, Entry]] = defaultdict(dict)
        items: dict[tuple[date, str, str], Instrument] = {}

        def add(item: Instrument, day: date, rows: np.ndarray) -> None:
            entry = self._book.entry(item)
            place = (day, item.exchange, item.name)
            items[place] = item
            places[place].setdefault(entry.symbol, (entry, rows))

        for key in self._store.unfiled(line.segment, line.name):
            for item, day, rows in self._days(key, first, last):
                if item is not None:
                    add(item, day, rows)
        for one in self._store.fallbacks():
            if (one.segment, one.name) == (line.segment, line.name) and first <= one.expiry <= last:
                for item, rows in self._from_fallback(one)[0]:
                    add(item, one.expiry, rows)
        for place in sorted(places):
            self._merge(place[0], items[place], places[place])

    def _merge(self, day: date, item: Instrument, given: dict[str, Entry]) -> None:
        path = self._book.home(item, day)
        try:
            source, held = self._shelf.read(path)
        except DayFileError as exc:
            self.notes.append(f"{self._shelf.title(path)} {exc}; it is left as it is")
            return
        if source not in (None, self._shelf.source):
            return
        contents = dict(held)
        for symbol, (entry, rows) in given.items():
            before = held.get(symbol)
            after = rows if before is None else merged([rows, before[1]])
            if before is None or not np.array_equal(before[1], after):
                contents[symbol] = (entry, after)
        if all(contents[symbol] is held.get(symbol) for symbol in contents):
            return
        ordered = [contents[symbol] for symbol in sorted(contents)]
        header = CandleHeader(
            day.isoformat(),
            WIDE,
            item.exchange,
            item.name,
            self._shelf.source,
            tuple(entry for entry, _ in ordered),
        )
        self.written += self._shelf.put(path, self._write(header, [rows for _, rows in ordered]))

    # --- out of the work folder -------------------------------------------------------------

    def clear(self, session: date) -> None:
        """Remove every answer that is wholly in the files. What stays is said, and is set
        aside after a fortnight, so that the work of a session does not grow for ever."""
        self._shelf.look_again()
        kept: set[str] = set()
        missing: Counter[str] = Counter()
        early: dict[str, set[date]] = defaultdict(set)
        for key in self._keys():
            for item, day, rows in self._days(key):
                if item is None:
                    missing[f"no list names {key[0]} {key[1]} {key[2]}, so no file"] += 1
                elif day < self._since:
                    path = self._book.home(item, day)
                    if self._is_written(path):
                        continue
                    early[self._shelf.title(path).rsplit(" ", 2)[0]].add(day)
                elif self._is_filed(item, day, rows):
                    continue
                else:
                    missing[self._shelf.title(self._book.home(item, day))] += 1
                kept |= self._store.packs_of(key)
        kept |= self._unfiled_fallbacks()
        self.notes += [
            f"{path} does not hold {count} answered instruments; their answers are kept"
            for path, count in sorted(missing.items())
        ]
        if early:
            days = set().union(*early.values())
            names = sorted(early)
            some = ", ".join(names[:_EXAMPLES]) + (" and more" if len(names) > _EXAMPLES else "")
            self.notes.append(
                f"no file of FYERS holds {some} on days from {min(days)} to {max(days)}, before "
                "DHAN_CANDLES_FROM; the answers are kept"
            )
        for pack in self._store.packs():
            if pack.name not in kept and not pack.odd:
                self._store.forget(pack.name)
                continue
            if pack.odd:
                self.notes.append(
                    f"{pack.odd} odd or unreadable things were answered; {pack.name} is kept "
                    "to look into"
                )
            asked = date.fromisoformat(pack.name.split("/", 1)[0])
            if asked < session - timedelta(days=ASIDE_AFTER_DAYS):
                self._store.set_aside(pack.name)
                words = f"not in the files; set aside in {ASIDE.as_posix()}"
                self._store.note_lost(f"answers in {pack.name}", session, words)

    def _is_written(self, path: Path) -> bool:
        """A day of FYERS' is as FYERS wrote it, file by file."""
        try:
            return self._shelf.read(path)[0] is not None
        except DayFileError:
            return False

    def _keys(self) -> Iterator[Key]:
        for line in self._store.lines():
            yield from self._store.unfiled(line.segment, line.name)
        for segment in (INDEX_SEGMENT, CASH_SEGMENT):
            yield from self._store.unfiled(segment)

    def _days(
        self, key: Key, first: date = date.min, last: date = date.max
    ) -> Iterator[tuple[Instrument | None, date, np.ndarray]]:
        """An instrument's unfiled candles day by day, each under its name of that day, or
        ``None`` for one that no list names."""
        rows = self._store.rows_of(key, first, last)
        numbers = (rows["stamp"] + OFFSET_SECONDS) // DAY_SECONDS
        for number in np.unique(numbers):
            mine = rows[numbers == number]
            day = ist_day(int(mine["stamp"][0]))
            yield self._book.form(key, day), day, mine

    def _is_filed(self, item: Instrument, day: date, rows: np.ndarray) -> bool:
        try:
            source, contents = self._shelf.read(self._book.home(item, day))
        except DayFileError:
            return False
        held = contents.get(self._book.entry(item).symbol)
        if held is None:
            return False
        filed = held[1][np.isin(held[1]["stamp"], rows["stamp"])]
        if source != self._shelf.source:  # another's own words for the same minutes
            return len(filed) == len(rows)
        return np.array_equal(filed, rows)

    # --- the fallback's answers ------------------------------------------------------------------

    def _from_fallback(
        self, one: Unserved
    ) -> tuple[list[tuple[Instrument, np.ndarray]], dict[str, int]]:
        """What the answers by distance hold for listed contracts, and what was odd in them."""
        records = self._store.rolling(one.segment, one.name, one.expiry)
        strikes = strikes_of((r.reply.text for r in records), one.expiry)
        listed = {
            (i.strike_paise, i.side): i
            for i in self._store.instruments(one.expiry, one.segment, one.name)
            if i.is_option and i.expiry == one.expiry
        }
        odd = dict(strikes.odd)
        unknown = strikes.rows.keys() - listed.keys()
        if unknown:
            odd["not listed"] = len(unknown)
        return [(listed[p], rows) for p, rows in strikes.rows.items() if p in listed], odd

    def _unfiled_fallbacks(self) -> set[str]:
        """The packs whose fallback answers are not yet wholly understood and filed."""
        kept: set[str] = set()
        unsettled = {(one.segment, one.name, one.expiry) for one in self._store.unserved()}
        for one in self._store.fallbacks():
            found, odd = self._from_fallback(one)
            filed = all(
                self._is_written(self._book.home(item, one.expiry))
                if one.expiry < self._since
                else self._has_minutes(item, one.expiry, rows)
                for item, rows in found
            )
            is_open = (one.segment, one.name, one.expiry) in unsettled
            if odd or not filed or is_open:
                kept |= self._store.packs_of_fallback(one)
            if odd or not filed:
                why = ", ".join(f"{count} {what}" for what, count in odd.items()) or "not filed"
                self.notes.append(f"{one.title}: answers by distance are kept ({why})")
        return kept

    def _has_minutes(self, item: Instrument, day: date, rows: np.ndarray) -> bool:
        """An answer by contract, where there is one, is the better word for a minute."""
        try:
            _, contents = self._shelf.read(self._book.home(item, day))
        except DayFileError:
            return False
        held = contents.get(self._book.entry(item).symbol)
        return held is not None and bool(np.isin(rows["stamp"], held[1]["stamp"]).all())
