"""Where every answer ends: in a file that holds it, read back, and only then removed.

``FNO`` holds every contract of an underlying on a day. Its contracts are not all asked on
the same evening, so a file gains the later ones by a merge: a minute that is in the file
stays, and a later answer may correct it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import date

import numpy as np

from app.candles_dhan.book import Book
from app.candles_dhan.dayfile import CandleHeader
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, Instrument
from app.candles_dhan.ist import days_between
from app.candles_dhan.shelf import WIDE, Contents, Shelf
from app.candles_dhan.store import Line, Store, key_of, merged


class Filing:
    def __init__(self, store: Store, shelf: Shelf, book: Book, since: date, write) -> None:
        """``write(header, rows)`` makes a file's bytes (``dayfile.candles_file``)."""
        self._store = store
        self._shelf = shelf
        self._book = book
        self._since = since
        self._write = write

    def widen(self) -> int:
        """Merge every unfiled contract into its underlying's file. How many were written."""
        written = 0
        for line in self._store.lines():
            for day, items in self._days(line):
                written += self._merge(line, day, items)
        return written

    def clear(self) -> list[str]:
        """Remove every answer that is wholly in the files. What stays is said."""
        self._shelf.look_again()
        kept: set[str] = set()
        unfiled: Counter[str] = Counter()
        examples: dict[str, str] = {}
        for item, day in self._answers():
            if not self._is_filed(item, day):
                path = self._shelf.title(self._book.home(item, day))
                unfiled[path] += 1
                examples.setdefault(path, self._book.entry(item).symbol)
                kept |= self._store.packs_of(item)
        notes = [
            f"{path} does not hold {count} answered instruments yet, such as {examples[path]}; "
            "their answers are kept"
            for path, count in unfiled.items()
        ]
        for pack in self._store.packs():
            if pack.odd:
                notes.append(
                    f"{pack.odd} odd or unreadable things were answered; "
                    f"_state/dhan/work/{pack.name} is kept to look into"
                )
            elif pack.name not in kept:
                self._store.forget(pack.name)
        return notes

    def _days(self, line: Line) -> Iterator[tuple[date, list[Instrument]]]:
        """The days the line's answers reach, each with the contracts that were asked."""
        asked = self._store.unfiled(line.segment, line.name)
        for day in days_between(max(line.first, self._since), line.last):
            listed = self._store.instruments(day, line.segment, line.name)
            # The fallback answers for an expiry, not for a contract.
            rescued = {i.expiry for i in listed if i.expiry == day and self._store.is_rescued(i)}
            items = [i for i in listed if key_of(i) in asked or i.expiry in rescued]
            if items:
                yield day, items

    def _merge(self, line: Line, day: date, items: list[Instrument]) -> bool:
        path = self._book.home(items[0], day)
        if self._shelf.is_anothers(path):
            return False
        held = self._shelf.contents(path)
        contents: Contents = dict(held)
        for item in items:
            rows = self._book.answered(item, day)
            if not len(rows):
                continue
            entry = self._book.entry(item)
            before = held.get(entry.symbol)
            after = rows if before is None else merged([rows, before[1]])
            if before is None or not np.array_equal(before[1], after):
                contents[entry.symbol] = (entry, after)
        if all(contents[symbol] is held.get(symbol) for symbol in contents):
            return False
        ordered = [contents[symbol] for symbol in sorted(contents)]
        header = CandleHeader(
            day.isoformat(),
            WIDE,
            items[0].exchange,
            line.name,
            self._shelf.source,
            tuple(entry for entry, _ in ordered),
        )
        return self._shelf.put(path, self._write(header, [rows for _, rows in ordered]))

    def _answers(self) -> Iterator[tuple[Instrument, date]]:
        """Each instrument and day with candles that are still only an answer."""
        for line in self._store.lines():
            for day, items in self._days(line):
                yield from ((item, day) for item in items)
        for segment in (INDEX_SEGMENT, CASH_SEGMENT):
            asked = self._store.unfiled(segment)
            span = self._store.span(segment)
            if span is None:
                continue
            for day in days_between(max(span[0], self._since), span[1]):
                for item in self._store.instruments(day, segment):
                    if key_of(item) in asked:
                        yield item, day

    def _is_filed(self, item: Instrument, day: date) -> bool:
        rows = self._book.answered(item, day)
        if not len(rows) or self._shelf.is_anothers(self._book.home(item, day)):
            return True
        filed = self._book.filed(item, day)
        at = np.searchsorted(filed["stamp"], rows["stamp"])
        return bool(len(filed)) and int(at[-1]) < len(filed) and np.array_equal(filed[at], rows)
