"""Where every answer ends: in a file that holds it, read back, and only then removed.

``FNO`` holds every contract of an underlying on a day. Its contracts are not all asked on
the same evening, so a file gains the later ones by a merge: a minute that is in the file
stays, and a later answer may correct it.

An answer is removed only if each of its candles was found in a file. The check starts from
the candles, not from the lists, so a candle no list accounts for is found missing too.

Days before the job's first are FYERS', and its files are never touched. An answer for them
goes once FYERS' file holds the instrument. Of a live future that file lacks the days up to
the last expiry, because FYERS gives another contract's candles for them; Dhan's are then the
only ones there are, so the answer that first brought them stays.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Container, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app.candles_dhan.book import Book
from app.candles_dhan.catalogue import Key
from app.candles_dhan.dayfile import SOURCE, CandleHeader, DayFileError, HeaderInstrument
from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, Instrument
from app.candles_dhan.ist import DAY_SECONDS, OFFSET_SECONDS, ist_day
from app.candles_dhan.rolling import strikes_of
from app.candles_dhan.shelf import WIDE, Shelf
from app.candles_dhan.store import ASIDE, NOT_IN_FYERS, Line, Store, Unserved, merged

# So many days of an underlying's contracts are held in memory at once.
DAYS_AT_ONCE = 3
# Answers that are still in no file after this are set aside.
ASIDE_AFTER_DAYS = 14
# Those with a day that may still join FYERS' files wait this long: FYERS' last files come
# within days of its end. Every evening goes through all that waits, so it cannot be for ever.
WAITING_AFTER_DAYS = 45
_EXAMPLES = 8

Entry = tuple[HeaderInstrument, np.ndarray]
Span = tuple[date, date]


@dataclass
class _Early:
    """What the answers hold for days before the first, and FYERS' files do not."""

    # By underlying: FYERS has written no file of it yet.
    unwritten: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))
    # By symbol: its file of that day is there, without them.
    futures: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))
    others: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))
    # The packs that keep the futures' candles, and those of them that hold a day which may
    # still be added to FYERS' files.
    spared: set[str] = field(default_factory=set)
    waiting: set[str] = field(default_factory=set)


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
        self._refused: Mapping[str, Container[date]] = {}
        self.written = 0
        self.notes: list[str] = []

    # --- into the files ------------------------------------------------------------------

    def widen(self) -> None:
        """Merge every unfiled contract into its underlying's file of each day."""
        for line in self._store.lines():
            first = max(line.first, self._since)
            for span in self._spans(first, line.last):
                self._widen(line, *span)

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

    def clear(self, session: date, refused: Mapping[str, Container[date]] | None = None) -> None:
        """Remove every answer that is wholly in the files. What stays is said, and is set
        aside after a fortnight, so that the work of a session does not grow for ever.
        ``refused``: by symbol, the days of futures that will never be added to FYERS' files.
        Any other day that these lack waits longer, for the adding takes some evenings."""
        self._refused = refused or {}
        self._shelf.look_again()
        kept: set[str] = set()
        missing: Counter[str] = Counter()
        early = _Early()
        # A few days at a time for all who share a file, not all days for one after another:
        # so each file is opened once, and not once for every instrument in it.
        for keys, first, last in self._groups():
            for span in self._spans(first, last):
                for key in keys:
                    if self._leaves_some(key, span, missing, early):
                        kept |= self._store.packs_of(key)
        kept |= self._unfiled_fallbacks()
        self.notes += [
            f"{path} does not hold {count} answered instruments; their answers are kept"
            for path, count in sorted(missing.items())
        ]
        self._write_down(early.others)
        self.notes += _early_notes(early)
        for pack in self._store.packs():
            is_spared = pack.name in early.spared
            if pack.name not in kept and not pack.odd and not is_spared:
                self._store.forget(pack.name)
                continue
            if pack.odd:
                self.notes.append(
                    f"{pack.odd} odd or unreadable things were answered; {pack.name} is kept "
                    "to look into"
                )
            asked = date.fromisoformat(pack.name.split("/", 1)[0])
            is_waiting = pack.name in early.waiting
            most = WAITING_AFTER_DAYS if is_waiting else ASIDE_AFTER_DAYS
            if asked < session - timedelta(days=most):
                self._store.set_aside(pack.name)
                where = f"set aside in {ASIDE.as_posix()}"
                if pack.name in kept or pack.odd or is_waiting:
                    words = f"not in the files; {where}"
                    self._store.note_lost(f"answers in {pack.name}", session, words)
                else:
                    self.notes.append(
                        f"{pack.name} is {where}: it has the candles of futures that FYERS' "
                        "files leave out"
                    )

    def _leaves_some(self, key: Key, span: Span, missing: Counter[str], early: _Early) -> bool:
        """Whether the instrument has a candle in these days that must not be lost with its
        answer. What it has is counted by reason."""
        left = False
        futures: dict[date, str] = {}
        for item, day, rows in self._days(key, *span):
            if item is None:
                missing[f"no list names {key[0]} {key[1]} {key[2]}, so no file"] += 1
                left = True
            elif day < self._since and not self._is_own(item, day):
                left |= self._is_left_early(item, day, early, futures)
            elif not self._is_filed(item, day, rows):
                missing[self._shelf.title(self._book.home(item, day))] += 1
                left = True
        if futures:
            for day, packs in self._store.pin(key, futures).items():
                early.spared |= packs
                if day not in self._refused.get(futures[day], ()):
                    early.waiting |= packs
        return left

    def _is_own(self, item: Instrument, day: date) -> bool:
        """The job wrote that day itself, when its first day was an earlier one."""
        return self._names(self._book.home(item, day))[0] == SOURCE

    def _write_down(self, others: Mapping[str, set[date]]) -> None:
        """A note has room for a few names; what is in no file is named in full on the disk."""
        if not others:
            return
        path = self._store.root / NOT_IN_FYERS
        known = read_json(path) or {}
        found = {
            symbol: sorted({*known.get(symbol, ()), *map(str, days)})
            for symbol, days in others.items()
        }
        write_json(path, dict(sorted((known | found).items())))

    def _is_left_early(
        self, item: Instrument, day: date, early: _Early, futures: dict[date, str]
    ) -> bool:
        """``futures``: gains the day if the instrument is a future whose file lacks it."""
        path = self._book.home(item, day)
        source, held = self._names(path)
        symbol = self._book.entry(item).symbol
        if symbol in held and self._shelf.is_whole(path):
            return False
        if item.is_future:
            early.futures[symbol].add(day)
            futures[day] = symbol
        elif source is None or symbol in held:  # none yet, or one that is damaged
            early.unwritten[self._shelf.title(path).rsplit(" ", 2)[0]].add(day)
            return True
        else:
            early.others[symbol].add(day)
        return False

    def _names(self, path: Path) -> tuple[str | None, frozenset[str]]:
        try:
            return self._shelf.names(path)
        except DayFileError:
            return None, frozenset()

    def _is_in_fyers(self, item: Instrument, day: date) -> bool:
        return self._book.entry(item).symbol in self._names(self._book.home(item, day))[1]

    def _groups(self) -> Iterator[tuple[list[Key], date, date]]:
        """The instruments with unfiled candles that share their files, and their days."""
        for line in self._store.lines():
            yield self._store.unfiled(line.segment, line.name), line.first, line.last
        for segment in (INDEX_SEGMENT, CASH_SEGMENT):
            if (reach := self._store.reach(segment)) is not None:
                yield self._store.unfiled(segment), *reach

    def _spans(self, first: date, last: date) -> Iterator[Span]:
        """The days before the first at once, since only names are looked at; then a few at
        a time."""
        if first < self._since:
            yield first, min(last, self._since - timedelta(days=1))
        first = max(first, self._since)
        while first <= last:
            yield first, min(first + timedelta(days=DAYS_AT_ONCE - 1), last)
            first += timedelta(days=DAYS_AT_ONCE)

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
                self._is_in_fyers(item, one.expiry)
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


def _early_notes(early: _Early) -> list[str]:
    found = []
    if early.unwritten:
        found.append(
            f"no file of FYERS holds {_named(early.unwritten)}, before DHAN_CANDLES_FROM; "
            "the answers are kept"
        )
    if early.futures:
        found.append(
            f"FYERS' files leave out {len(early.futures)} futures that Dhan has candles of: "
            f"{_named(early.futures)}, before DHAN_CANDLES_FROM; the answers are kept"
        )
    if early.others:
        found.append(
            f"FYERS' files do not hold {len(early.others)} options or stocks that Dhan has "
            f"candles of: {_named(early.others)}; those candles are in no file, and all are "
            f"named in {NOT_IN_FYERS.as_posix()}"
        )
    return found


def _named(some: Mapping[str, set[date]]) -> str:
    days = set().union(*some.values())
    names = sorted(some)
    more = " and more" if len(names) > _EXAMPLES else ""
    return f"{', '.join(names[:_EXAMPLES])}{more} on days from {min(days)} to {max(days)}"
