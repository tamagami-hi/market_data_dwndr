"""What Dhan has answered and is not filed yet, and how far each instrument is held.

Everything is under ``_state/dhan``. ``work`` holds the answers as they came, until their
candles are in the day files. ``lists`` holds Dhan's list of each day, the only record of
what an id meant. ``store.sqlite`` says where things are and what is held. One process
writes at a time, under a lock.
"""

from __future__ import annotations

import fcntl
import logging
import sqlite3
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from app.candles_dhan.answers import AnswerError, Candles, read_candles
from app.candles_dhan.catalogue import (
    CATALOGUE_SCHEMA,
    FIELDS,
    LISTS,
    Catalogue,
    Key,
    instrument_of,
    key_of,
)
from app.candles_dhan.client import INTRADAY, Ask, Reply
from app.candles_dhan.dayfile import NO_CANDLES
from app.candles_dhan.files import make_folder
from app.candles_dhan.given import GIVEN_SCHEMA, Given, by_day, days_of
from app.candles_dhan.instruments import CONTRACTS, Instrument
from app.candles_dhan.ist import DAY, day_start, ist_day
from app.candles_dhan.packs import Packs, Place, Record, decode, encode

logger = logging.getLogger(__name__)

STATE = Path("_state") / "dhan"
WORK = STATE / "work"
ASIDE = STATE / "aside"
# Every contract whose candles are in no file because FYERS' files of those days lack it.
NOT_IN_FYERS = STATE / "not-in-fyers-files.json"
# Every commit is on the disk before the next question: an answer may be the only copy.
SYNCHRONOUS = "FULL"
# A contract that traded this recently should have a candle on its last day.
RECENTLY_DAYS = 7
# An instrument that failed on so many sessions no longer holds a file up, and one that has
# expired is no longer asked for.
GIVEN_UP_AFTER = 3
_RESCUED, _LOST = 1, 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answer (
    id INTEGER PRIMARY KEY, path TEXT, segment TEXT, security INTEGER, name TEXT, expiry TEXT,
    first TEXT, last TEXT, refusal TEXT, candles INTEGER, odd INTEGER,
    pack TEXT, start INTEGER, size INTEGER
);
CREATE INDEX IF NOT EXISTS answer_of ON answer (segment, security, expiry, last);
CREATE INDEX IF NOT EXISTS answer_in ON answer (pack, start);
CREATE TABLE IF NOT EXISTS held (
    segment TEXT, security INTEGER, expiry TEXT, upto TEXT, first_stamp INTEGER,
    last_day TEXT, last_crc INTEGER, PRIMARY KEY (segment, security, expiry)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS failure (
    segment TEXT, security INTEGER, expiry TEXT, session TEXT,
    PRIMARY KEY (segment, security, expiry, session)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS changed (
    segment TEXT, security INTEGER, expiry TEXT, day TEXT,
    PRIMARY KEY (segment, security, expiry, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS lacking (
    segment TEXT, security INTEGER, expiry TEXT, day TEXT, title TEXT,
    PRIMARY KEY (segment, security, expiry, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS lost (what TEXT PRIMARY KEY, day TEXT, words TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS unserved (
    segment TEXT, exchange TEXT, name TEXT, expiry TEXT, settled INTEGER,
    PRIMARY KEY (segment, exchange, name, expiry)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS pinned (
    segment TEXT, security INTEGER, expiry TEXT, day TEXT, pack TEXT,
    PRIMARY KEY (segment, security, expiry, day, pack)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS near (
    segment TEXT, security INTEGER, expiry TEXT, PRIMARY KEY (segment, security, expiry)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS request (day TEXT PRIMARY KEY, asked INTEGER) WITHOUT ROWID;
"""


class StoreError(Exception):
    pass


class StoreBusy(StoreError):
    """Another run of the job holds the store."""


@dataclass(frozen=True, slots=True)
class Held:
    """What is held of one instrument: every day to ``to``, candles or none."""

    to: date | None = None
    first_stamp: int | None = None
    last_day: date | None = None


@dataclass(frozen=True, slots=True)
class Unserved:
    """One expiry whose options Dhan did not serve on their last evening."""

    segment: str
    exchange: str
    name: str
    expiry: date

    @property
    def title(self) -> str:
        return f"{self.exchange} {self.name} {self.expiry}"


@dataclass(frozen=True, slots=True)
class Line:
    """One underlying's contracts with answers that are not filed yet, and their days."""

    segment: str
    name: str
    first: date
    last: date


@dataclass(frozen=True, slots=True)
class Pack:
    name: str
    # Candles that were left out as odd, and answers that could not be read at all.
    odd: int


NOTHING = Held()


class Store(Catalogue, Given):
    def __init__(self, root: Path) -> None:
        self.root = root
        try:
            for folder in (root / WORK, root / LISTS):
                make_folder(folder)
            self._lock = (root / STATE / "lock").open("w")
        except OSError as exc:
            raise StoreError(f"cannot write under {root}: {exc.strerror}") from exc
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            raise StoreBusy(f"another run of the job holds {root / STATE}") from None
        self._packs = Packs(root / WORK)
        self._db = sqlite3.connect(root / STATE / "store.sqlite")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute(f"PRAGMA synchronous = {SYNCHRONOUS}")
        self._db.executescript(CATALOGUE_SCHEMA + GIVEN_SCHEMA + _SCHEMA)
        self._index_lists()
        self._drop_vanished()
        self._index_packs()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._packs.close()
        self._db.close()
        self._lock.close()

    # --- answers --------------------------------------------------------------------

    def keep(self, ask: Ask, reply: Reply, *, session: date, asked_at: int, whole: bool) -> Candles:
        """Keep one answer and return its candles. An answer that cannot be read raises
        ``AnswerError`` after it is kept."""
        record = Record(ask, reply, asked_at, whole)
        place = self._packs.append(session, ask.instrument.segment, encode(record))
        return self._index(record, place, strict=True)

    def is_news(self, ask: Ask, reply: Reply) -> bool:
        """Whether an answer has a candle for a day Dhan had given none for, or cannot be
        read. One that has neither need not be kept."""
        try:
            found = _candles_in(Record(ask, reply, 0, True))
        except AnswerError:
            return True
        return bool(days_of(found.rows) - self.given(key_of(ask.instrument)))

    def lines(self) -> list[Line]:
        """The underlyings whose contracts have candles that are not filed yet."""
        rows = self._db.execute(
            "SELECT segment, name, min(first), max(last) FROM answer WHERE expiry != '' "
            "AND (candles > 0 OR path != ?) GROUP BY segment, name ORDER BY segment, name",
            (INTRADAY,),
        )
        return [Line(*r[:2], *map(date.fromisoformat, r[2:])) for r in rows.fetchall()]

    def unfiled(self, segment: str, name: str | None = None) -> list[Key]:
        """The instruments with candles among the answers that are not filed yet."""
        rows = self._db.execute(
            "SELECT DISTINCT segment, security, expiry FROM answer "
            "WHERE segment = ? AND (? IS NULL OR name = ?) AND candles > 0 "
            "ORDER BY expiry, security",
            (segment, name, name),
        )
        return rows.fetchall()

    def reach(self, segment: str) -> tuple[date, date] | None:
        """The days between which a segment's answers with candles lie, not filed yet."""
        [(first, last)] = self._db.execute(
            "SELECT min(first), max(last) FROM answer WHERE segment = ? AND candles > 0",
            (segment,),
        )
        return (date.fromisoformat(first), date.fromisoformat(last)) if first else None

    def oldest_unfiled(self) -> date | None:
        """The first day any answer that is not filed yet reaches back to."""
        [(day,)] = self._db.execute("SELECT min(first) FROM answer WHERE candles > 0")
        return date.fromisoformat(day) if day else None

    def fallbacks(self) -> list[Unserved]:
        """The expiries whose answers by distance from the money are not filed yet."""
        rows = self._db.execute(
            """SELECT DISTINCT u.segment, u.exchange, u.name, u.expiry
            FROM unserved AS u JOIN answer AS a USING (segment, name, expiry)
            WHERE a.path != ?""",
            (INTRADAY,),
        )
        return [Unserved(*row[:3], date.fromisoformat(row[3])) for row in rows.fetchall()]

    def packs(self) -> list[Pack]:
        rows = self._db.execute("SELECT pack, sum(odd) FROM answer GROUP BY pack ORDER BY pack")
        return [Pack(*row) for row in rows.fetchall()]

    def packs_of(self, key: Key) -> set[str]:
        rows = self._db.execute(
            "SELECT DISTINCT pack FROM answer WHERE segment = ? AND security = ? AND expiry = ?",
            key,
        )
        return {pack for (pack,) in rows}

    def pin(self, key: Key, days: Iterable[date]) -> dict[date, set[str]]:
        """By day, the packs that keep an instrument's candles of it: the first answers that
        between them had all its minutes. That is settled once, so that the same candles,
        answered again every evening, hold nothing up."""
        rows = self._db.execute(
            "SELECT day, pack FROM pinned WHERE segment = ? AND security = ? AND expiry = ?", key
        )
        found: dict[date, set[str]] = {}
        for day, pack in rows.fetchall():
            found.setdefault(date.fromisoformat(day), set()).add(pack)
        new = {day: set() for day in days if day not in found}
        if new:
            self._find_packs(key, new)
            with self._db:
                self._db.executemany(
                    "INSERT INTO pinned VALUES (?, ?, ?, ?, ?)",
                    [(*key, f"{day}", pack) for day, packs in new.items() for pack in packs],
                )
        return {day: (found | new)[day] for day in days}

    def _find_packs(self, key: Key, packs: dict[date, set[str]]) -> None:
        answers = self._db.execute(
            "SELECT pack, start, size FROM answer WHERE segment = ? AND security = ? "
            "AND expiry = ? AND path = ? AND candles > 0 ORDER BY id",
            (*key, INTRADAY),
        ).fetchall()
        seen: dict[date, set[int]] = {day: set() for day in packs}
        for pack, start, size in answers:
            rows = _candles_in(decode(self._packs.read(Place(pack, start, size)))).rows
            for day, mine in by_day(rows):
                minutes = set(mine["stamp"].tolist())
                if day in packs and minutes - seen[day]:
                    seen[day] |= minutes
                    packs[day].add(pack)

    def packs_of_fallback(self, one: Unserved) -> set[str]:
        rows = self._db.execute(
            "SELECT DISTINCT pack FROM answer WHERE segment = ? AND name = ? AND expiry = ? "
            "AND path != ?",
            (one.segment, one.name, one.expiry.isoformat(), INTRADAY),
        )
        return {pack for (pack,) in rows}

    def forget(self, pack: str) -> None:
        """Remove answers whose candles are filed. What is held stays known."""
        with self._db:
            self._db.execute("DELETE FROM answer WHERE pack = ?", (pack,))
            self._db.execute("DELETE FROM pinned WHERE pack = ?", (pack,))
        self._packs.remove(pack)

    def set_aside(self, pack: str) -> None:
        """Keep a pack's file, and stop working on it."""
        with self._db:
            self._db.execute("DELETE FROM answer WHERE pack = ?", (pack,))
        self._packs.move(pack, self.root / ASIDE)

    def was_refused(self, item: Instrument) -> bool:
        """Whether Dhan's last word on it was a refusal."""
        row = self._one(
            "SELECT refusal FROM answer WHERE segment = ? AND security = ? AND expiry = ? "
            "ORDER BY id DESC LIMIT 1",
            key_of(item),
        )
        return row is not None and row[0] is not None

    def held(self, item: Instrument) -> Held:
        row = self._one(
            "SELECT upto, first_stamp, last_day FROM held "
            "WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        return _held(row) if row else NOTHING

    def held_all(self) -> dict[Key, Held]:
        rows = self._db.execute(
            "SELECT segment, security, expiry, upto, first_stamp, last_day FROM held"
        )
        return {row[:3]: _held(row[3:]) for row in rows}

    def traded_on(self, option: Instrument, day: date) -> bool:
        """Whether any option of the same expiry is held with a candle on ``day``."""
        row = self._one(
            """SELECT 1 FROM instrument AS i JOIN held USING (segment, security, expiry)
            WHERE i.segment = ? AND i.name = ? AND i.expiry = ? AND i.side != ''
            AND held.last_day = ? LIMIT 1""",
            (option.segment, option.name, option.expiry.isoformat(), day.isoformat()),
        )
        return row is not None

    def rows(self, item: Instrument, first: date, last: date) -> np.ndarray:
        """The candles of the days asked for; the latest answer wins a minute."""
        return self.rows_of(key_of(item), first, last)

    def rows_of(self, key: Key, first: date = date.min, last: date = date.max) -> np.ndarray:
        places = self._db.execute(
            "SELECT pack, start, size FROM answer WHERE segment = ? AND security = ? "
            "AND expiry = ? AND path = ? AND candles > 0 AND first <= ? AND last >= ? "
            "ORDER BY id DESC",
            (*key, INTRADAY, last.isoformat(), first.isoformat()),
        )
        found = [_candles_in(decode(self._packs.read(Place(*p)))).rows for p in places]
        if not found:
            return NO_CANDLES
        together = merged(found)
        whole = first == date.min and last == date.max
        return together if whole else _between(together, first, last)

    def rolling(self, segment: str, name: str, expiry: date) -> list[Record]:
        """The answers of the fallback for one expiry, oldest first."""
        places = self._db.execute(
            "SELECT pack, start, size FROM answer WHERE segment = ? AND name = ? "
            "AND expiry = ? AND path != ? ORDER BY id",
            (segment, name, expiry.isoformat(), INTRADAY),
        )
        return [decode(self._packs.read(Place(*place))) for place in places]

    def changed(self) -> list[tuple[Instrument, date]]:
        """Days whose candles a later answer gave differently."""
        found = []
        for *key, day in self._db.execute("SELECT * FROM changed").fetchall():
            place = self._one(
                "SELECT pack, start, size FROM answer WHERE segment = ? AND security = ? "
                "AND expiry = ? ORDER BY id DESC LIMIT 1",
                tuple(key),
            )
            item = decode(self._packs.read(Place(*place))).ask.instrument
            found.append((item, date.fromisoformat(day)))
        return found

    def settle_changed(self, settled: Iterable[tuple[Instrument, date]]) -> None:
        with self._db:
            self._db.executemany(
                "DELETE FROM changed WHERE segment = ? AND security = ? AND expiry = ? AND day = ?",
                [(*key_of(item), day.isoformat()) for item, day in settled],
            )

    def expired(self, first: date, before: date, *, also: str = "") -> list[Instrument]:
        """Contracts whose last day fell in the range, each in its last form.

        An id goes on under another expiry when the exchange moves the day, and then the old
        day never was one. It does as well when Dhan gives it to a new contract, but only
        after the old one was listed to its end."""
        rows = self._db.execute(
            f"""SELECT {FIELDS} FROM instrument AS i WHERE expiry >= ? AND expiry < ?
            AND last_listed = (
                SELECT max(last_listed) FROM instrument AS other
                WHERE other.segment = i.segment AND other.security = i.security
                AND other.expiry = i.expiry)
            AND (last_listed >= coalesce((SELECT max(day) FROM list WHERE day < i.expiry), '')
                OR NOT EXISTS (
                    SELECT 1 FROM instrument AS later
                    WHERE later.segment = i.segment AND later.security = i.security
                    AND later.last_listed > i.last_listed))
            {also} ORDER BY segment, security""",
            (first.isoformat(), before.isoformat()),
        )
        return [instrument_of(row) for row in rows]

    def expired_unheld(
        self, first: date, before: date, *, given_up_after: int = 1_000_000
    ) -> list[Instrument]:
        """Those whose last day was not answered. The ones that failed on
        ``given_up_after`` sessions are left out."""
        unanswered = f"""AND NOT EXISTS (
                SELECT 1 FROM held WHERE held.segment = i.segment
                AND held.security = i.security AND held.expiry = i.expiry
                AND held.upto >= i.expiry)
            AND (SELECT count(*) FROM failure AS f WHERE f.segment = i.segment
                AND f.security = i.security AND f.expiry = i.expiry) < {given_up_after:d}"""
        return self.expired(first, before, also=unanswered)

    def note_unserved(self, item: Instrument) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO unserved VALUES (?, ?, ?, ?, 0)",
                _place(item),
            )

    def unserved(self) -> list[Unserved]:
        rows = self._db.execute(
            "SELECT segment, exchange, name, expiry FROM unserved WHERE NOT settled "
            "ORDER BY expiry, segment DESC, name"
        )
        return [Unserved(*row[:3], date.fromisoformat(row[3])) for row in rows]

    def settle_unserved(
        self, one: Unserved, *, rescued: bool, near: Iterable[Instrument] = ()
    ) -> None:
        """``rescued``: the fallback holds its last day, for the contracts ``near`` the
        money. If not, that day is lost."""
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO near VALUES (?, ?, ?)", [key_of(item) for item in near]
            )
            self._db.execute(
                "UPDATE unserved SET settled = ? WHERE segment = ? AND exchange = ? "
                "AND name = ? AND expiry = ?",
                (_RESCUED if rescued else _LOST, *_place(one)),
            )

    def is_rescued(self, item: Instrument) -> bool:
        """Whether its expiry's last day comes from the fallback."""
        row = self._one(
            "SELECT settled FROM unserved WHERE segment = ? AND exchange = ? AND name = ? "
            "AND expiry = ?",
            _place(item),
        )
        return row is not None and row[0] == _RESCUED

    def near(self) -> set[Key]:
        """The contracts whose last day came from the fallback."""
        return set(self._db.execute("SELECT segment, security, expiry FROM near"))

    # --- failures and the day's count -------------------------------------------------

    def note_failure(self, item: Instrument, session: date) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO failure VALUES (?, ?, ?, ?)",
                (*key_of(item), session.isoformat()),
            )

    def failed(self) -> set[Key]:
        """Whoever could not be asked since it last answered."""
        return set(self._db.execute("SELECT DISTINCT segment, security, expiry FROM failure"))

    def failures(self, item: Instrument) -> int:
        """On how many sessions it could not be asked since it last answered."""
        [(count,)] = self._db.execute(
            "SELECT count(*) FROM failure WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        return count

    def note_lacking(self, items: Iterable[tuple[Instrument, str]], day: date) -> None:
        """A file of ``day`` is written without these, each with its title for the report."""
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO lacking VALUES (?, ?, ?, ?, ?)",
                [(*key_of(item), day.isoformat(), title) for item, title in items],
            )

    def lacking(self) -> list[str]:
        """The newest first: a file that lacks a contract long gone will never be whole."""
        rows = self._db.execute("SELECT title, day FROM lacking ORDER BY day DESC, title")
        return [f"{title} {day}" for title, day in rows]

    def note_lost(self, what: str, day: date, words: str) -> None:
        """Something of ``day`` that can never be had again. ``what`` is said once."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO lost VALUES (?, ?, ?)", (what, day.isoformat(), words)
            )

    def note_found(self, what: str) -> None:
        """It was not lost after all."""
        with self._db:
            self._db.execute("DELETE FROM lost WHERE what = ?", (what,))

    def lost(self, since: date) -> list[str]:
        rows = self._db.execute(
            "SELECT what, words FROM lost WHERE day >= ? ORDER BY day, what", (since.isoformat(),)
        )
        return [f"{what}: {words}" for what, words in rows]

    def count_requests(self, day: date, asked: int = 1) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO request VALUES (?, ?) ON CONFLICT (day) DO UPDATE "
                "SET asked = asked + excluded.asked",
                (day.isoformat(), asked),
            )

    def requests(self, day: date) -> int:
        row = self._one("SELECT asked FROM request WHERE day = ?", (day.isoformat(),))
        return row[0] if row else 0

    # --- building the index -----------------------------------------------------------

    def _drop_vanished(self) -> None:
        """Answers whose pack is gone are not held any more: they are asked again."""
        there = set(self._packs.names())
        for pack in self.packs():
            if pack.name not in there:
                logger.warning("the answers in %s are gone; they are asked for again", pack.name)
                with self._db:
                    self._db.execute(
                        "DELETE FROM held WHERE (segment, security, expiry) IN "
                        "(SELECT segment, security, expiry FROM answer WHERE pack = ?)",
                        (pack.name,),
                    )
                    self._forget_given(pack.name)
                    self._db.execute("DELETE FROM answer WHERE pack = ?", (pack.name,))
                    self._db.execute("DELETE FROM pinned WHERE pack = ?", (pack.name,))
                    # Without an answer nobody can say what they were changed to.
                    self._db.execute(
                        "DELETE FROM changed WHERE NOT EXISTS (SELECT 1 FROM answer AS a "
                        "WHERE a.segment = changed.segment AND a.security = changed.security "
                        "AND a.expiry = changed.expiry)"
                    )
                day = date.fromisoformat(pack.name.split("/", 1)[0])
                words = "vanished from the disk before they were filed; asked for again"
                self.note_lost(f"the answers in {pack.name}", day, words)

    def _index_packs(self) -> None:
        ends = dict(self._db.execute("SELECT pack, max(start + size) FROM answer GROUP BY pack"))
        for name in self._packs.names():
            end = ends.get(name, 0)
            if self._packs.size(name) > end:
                for place, frame in self._packs.tail(name, end):
                    self._index(decode(frame), place, strict=False)

    def _index(self, record: Record, place: Place, *, strict: bool) -> Candles:
        ask, item = record.ask, record.ask.instrument
        unread: AnswerError | None = None
        try:
            found = _candles_in(record)
        except AnswerError as exc:
            found, unread = Candles(NO_CANDLES), exc
        with self._db:
            self._db.execute(
                "INSERT INTO answer (path, segment, security, name, expiry, first, last, "
                "refusal, candles, odd, pack, start, size) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ask.path,
                    *key_of(item)[:2],
                    item.name,
                    key_of(item)[2],
                    ask.first.isoformat(),
                    ask.last.isoformat(),
                    record.reply.refusal,
                    len(found.rows),
                    1 if unread else sum(found.odd.get(what, 0) for what in ("price", "stamp")),
                    place.pack,
                    place.offset,
                    place.size,
                ),
            )
            if ask.path == INTRADAY and unread is None:
                new = self._note_given(item, key_of(item), ask.first, found.rows)
                self._write_again(item, new)
                if record.whole:
                    self._hold(record, found.rows)
        if unread is not None and strict:
            raise unread
        return found

    def _hold(self, record: Record, rows: np.ndarray) -> None:
        key, ask = key_of(record.ask.instrument), record.ask
        row = self._one(
            "SELECT upto, first_stamp, last_day, last_crc FROM held "
            "WHERE segment = ? AND security = ? AND expiry = ?",
            key,
        )
        upto, first_stamp, last_day, last_crc = row or (None, None, None, None)
        if last_day and not record.reply.refusal and ask.first.isoformat() <= last_day:
            day = date.fromisoformat(last_day)
            if day <= ask.last and _crc(rows, day) != last_crc:
                self._db.execute(
                    "INSERT OR IGNORE INTO changed VALUES (?, ?, ?, ?)", (*key, last_day)
                )
                last_crc = _crc(rows, day)
        if len(rows):
            start = int(rows["stamp"][0])
            first_stamp = start if first_stamp is None else min(first_stamp, start)
            newest = ist_day(int(rows["stamp"][-1]))
            if last_day is None or newest.isoformat() > last_day:
                last_day, last_crc = newest.isoformat(), _crc(rows, newest)
        silent = _is_silent(record, rows, before=(row or (None,) * 3)[2], was_held=bool(upto))
        if silent and len(rows):
            upto = max(upto or "", (ask.last - DAY).isoformat())
        elif not silent:
            upto = max(upto or "", ask.last.isoformat())
        self._db.execute(
            "INSERT OR REPLACE INTO held VALUES (?, ?, ?, ?, ?, ?, ?)",
            (*key, upto, first_stamp, last_day, last_crc),
        )
        # A question for older days says nothing of the one that failed.
        is_ahead = not (row and row[0]) or ask.last.isoformat() > row[0]
        if not silent and is_ahead:
            self._db.execute(
                "DELETE FROM failure WHERE segment = ? AND security = ? AND expiry = ?", key
            )
        self._fill_in(key, ask, rows)

    def _write_again(self, item: Instrument, new: set[date]) -> None:
        """Days this job may have written a file for before Dhan gave the future's candles."""
        upto, first = self.held(item).to, self.first_list()
        if upto is None or first is None:
            return
        self._db.executemany(
            "INSERT OR IGNORE INTO changed VALUES (?, ?, ?, ?)",
            [(*key_of(item), day.isoformat()) for day in new if first <= day <= upto],
        )

    def _fill_in(self, key: Key, ask: Ask, rows: np.ndarray) -> None:
        """Files that were written without this instrument are written again with it."""
        span = (*key, ask.first.isoformat(), ask.last.isoformat())
        where = "segment = ? AND security = ? AND expiry = ? AND day >= ? AND day <= ?"
        for (day,) in self._db.execute(f"SELECT day FROM lacking WHERE {where}", span).fetchall():
            when = date.fromisoformat(day)
            if len(_between(rows, when, when)):
                self._db.execute("INSERT OR IGNORE INTO changed VALUES (?, ?, ?, ?)", (*key, day))
        self._db.execute(f"DELETE FROM lacking WHERE {where}", span)


def _is_silent(record: Record, rows: np.ndarray, *, before: str | None, was_held: bool) -> bool:
    """Whether a contract's last day is still not known although Dhan has answered.

    Later it cannot be asked for again, so a silence is believed only where it is likely:
    from an option Dhan still serves that did not trade that day, or never did. ``before``
    is the last day with a candle that was known, ``was_held`` whether any day was.
    """
    ask = record.ask
    expiry = ask.instrument.expiry
    if expiry is None or expiry != ask.last:
        return False
    if len(rows) and ist_day(int(rows["stamp"][-1])) == expiry:
        return False
    refused = record.reply.refusal is not None
    last_day = ist_day(int(rows["stamp"][-1])).isoformat() if len(rows) else before
    if last_day is None:
        return refused and not was_held
    if date.fromisoformat(last_day) < expiry - timedelta(days=RECENTLY_DAYS):
        return False
    forgets = not len(rows) and ask.first.isoformat() <= last_day
    return refused or forgets or ask.instrument.is_future


def _candles_in(record: Record) -> Candles:
    ask = record.ask
    if record.reply.refusal is not None or ask.path != INTRADAY:
        return Candles(NO_CANDLES)
    found = read_candles(record.reply.text, has_oi=ask.instrument.kind in CONTRACTS)
    # Dhan's word for the end of a range is not trusted: only the days asked count.
    return Candles(_between(found.rows, ask.first, ask.last), found.odd)


def _place(one: Unserved | Instrument) -> tuple[str, str, str, str]:
    return one.segment, one.exchange, one.name, one.expiry.isoformat()


def merged(newest_first: list[np.ndarray]) -> np.ndarray:
    together = np.concatenate(newest_first)
    _, first = np.unique(together["stamp"], return_index=True)
    return together[first]


def _between(rows: np.ndarray, first: date, last: date) -> np.ndarray:
    low, high = day_start(first), day_start(last) + 86_400
    return rows[(rows["stamp"] >= low) & (rows["stamp"] < high)]


def _crc(rows: np.ndarray, day: date) -> int:
    return zlib.crc32(_between(rows, day, day).tobytes())


def _held(row: tuple) -> Held:
    upto, first_stamp, last_day = row
    return Held(
        date.fromisoformat(upto) if upto else None,
        first_stamp,
        date.fromisoformat(last_day) if last_day else None,
    )
