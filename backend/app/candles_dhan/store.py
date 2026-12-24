"""What Dhan has answered and is not filed yet, and how far each instrument is held.

Everything is under ``_state/dhan``. ``work`` holds the answers as they came, until their
candles are in the day files. ``lists`` holds Dhan's list of each day, the only record of
what an id meant. ``store.sqlite`` says where things are and what is held. One process
writes at a time, under a lock.
"""

from __future__ import annotations

import fcntl
import io
import sqlite3
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import zstandard

from app.candles_dhan.answers import AnswerError, Candles, read_candles
from app.candles_dhan.client import INTRADAY, Ask, Reply
from app.candles_dhan.dayfile import NO_CANDLES
from app.candles_dhan.files import write_whole
from app.candles_dhan.instruments import CONTRACTS, Instrument, ListError, Listing, read_list
from app.candles_dhan.ist import day_start, ist_day
from app.candles_dhan.packs import Packs, Place, Record, decode, encode

STATE = Path("_state") / "dhan"
WORK = STATE / "work"
LISTS = STATE / "lists"
_LIST_SUFFIX = ".csv.zst"
_LIST_LEVEL = 12
# A list this much shorter than the last one was cut on its way.
_LEAST_OF_LAST_LIST = 0.5
_RESCUED, _LOST = 1, 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS instrument (
    exchange TEXT, segment TEXT, security INTEGER, kind TEXT, name TEXT, series TEXT,
    expiry TEXT, strike INTEGER, side TEXT, flag TEXT, first_listed TEXT, last_listed TEXT,
    PRIMARY KEY (segment, security, expiry, name, series, strike, side)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS instrument_line ON instrument (segment, name);
CREATE TABLE IF NOT EXISTS list (
    day TEXT PRIMARY KEY, instruments INTEGER, fetched_at REAL
) WITHOUT ROWID;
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
CREATE TABLE IF NOT EXISTS unserved (
    segment TEXT, exchange TEXT, name TEXT, expiry TEXT, settled INTEGER,
    PRIMARY KEY (segment, exchange, name, expiry)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS request (day TEXT PRIMARY KEY, asked INTEGER) WITHOUT ROWID;
"""
_FIELDS = "exchange, segment, security, kind, name, series, expiry, strike, side, flag"

Key = tuple[str, int, str]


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


def key_of(item: Instrument) -> Key:
    return item.segment, item.security_id, item.expiry.isoformat() if item.expiry else ""


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        try:
            for folder in (root / WORK, root / LISTS):
                folder.mkdir(parents=True, exist_ok=True)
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
        self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.executescript(_SCHEMA)
        self._index_lists()
        self._index_packs()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._packs.close()
        self._db.close()
        self._lock.close()

    # --- Dhan's lists ---------------------------------------------------------------

    def save_list(self, day: date, data: bytes, *, fetched_at: float = 0.0) -> Listing:
        """Keep the list of ``day`` as it came and learn its instruments."""
        listing = _parsed(data)
        last = self._one("SELECT instruments FROM list ORDER BY day DESC LIMIT 1")
        if last and len(listing.instruments) < last[0] * _LEAST_OF_LAST_LIST:
            raise ListError(
                f"the list holds {len(listing.instruments)} instruments, the last one {last[0]}"
            )
        packed = zstandard.ZstdCompressor(level=_LIST_LEVEL).compress(data)
        write_whole(self.root / LISTS / f"{day}{_LIST_SUFFIX}", packed)
        self._learn(day, listing, fetched_at)
        return listing

    def newest_list(self) -> date | None:
        [(day,)] = self._db.execute("SELECT max(day) FROM list")
        return date.fromisoformat(day) if day else None

    def list_time(self) -> float:
        """When the newest list was fetched, or 0 when that is not known."""
        row = self._one("SELECT fetched_at FROM list ORDER BY day DESC LIMIT 1")
        return row[0] if row else 0.0

    def instruments(
        self, day: date, segment: str | None = None, name: str | None = None
    ) -> list[Instrument]:
        """What was listed on ``day``: a contract the list has dropped on its last day too."""
        [(first, newest)] = self._db.execute("SELECT min(day), max(day) FROM list")
        if first is None:
            return []
        known, since = min(day.isoformat(), newest), max(day.isoformat(), first)
        rows = self._db.execute(
            f"""SELECT {_FIELDS} FROM instrument AS i
            WHERE (:segment IS NULL OR segment = :segment) AND (:name IS NULL OR name = :name)
            AND first_listed <= :since AND (expiry = '' OR expiry >= :day) AND (
                last_listed >= :known OR (expiry = :day AND NOT EXISTS (
                    SELECT 1 FROM instrument AS other
                    WHERE other.segment = i.segment AND other.security = i.security
                    AND other.last_listed >= :known AND other.first_listed <= :since)))
            ORDER BY segment, security, expiry""",
            {
                "since": since,
                "known": known,
                "day": day.isoformat(),
                "segment": segment,
                "name": name,
            },
        )
        return [_instrument(row) for row in rows]

    def expiries(self, exchange: str, name: str, kinds: Iterable[str]) -> list[date]:
        """Every expiry ever listed for an underlying, past ones among them."""
        wanted = tuple(sorted(kinds))
        marks = ", ".join("?" * len(wanted))
        rows = self._db.execute(
            f"SELECT DISTINCT expiry FROM instrument WHERE exchange = ? AND name = ? "
            f"AND kind IN ({marks}) ORDER BY expiry",
            (exchange, name, *wanted),
        )
        return [date.fromisoformat(expiry) for (expiry,) in rows if expiry]

    def first_listed(self, item: Instrument) -> date | None:
        """The day it appeared on a list, or ``None`` when it was on the very first."""
        row = self._one(
            "SELECT min(first_listed) FROM instrument "
            "WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        [(first,)] = self._db.execute("SELECT min(day) FROM list")
        if row is None or row[0] is None or row[0] == first:
            return None
        return date.fromisoformat(row[0])

    # --- answers --------------------------------------------------------------------

    def keep(self, ask: Ask, reply: Reply, *, session: date, asked_at: int, whole: bool) -> Candles:
        """Keep one answer and return its candles. An answer that cannot be read raises
        ``AnswerError`` after it is kept."""
        record = Record(ask, reply, asked_at, whole)
        place = self._packs.append(session, ask.instrument.segment, encode(record))
        return self._index(record, place, strict=True)

    def lines(self) -> list[Line]:
        """The underlyings whose contracts have candles that are not filed yet."""
        rows = self._db.execute(
            "SELECT segment, name, min(first), max(last) FROM answer WHERE expiry != '' "
            "AND (candles > 0 OR path != ?) GROUP BY segment, name ORDER BY segment, name",
            (INTRADAY,),
        )
        return [Line(*r[:2], *map(date.fromisoformat, r[2:])) for r in rows.fetchall()]

    def span(self, segment: str) -> tuple[date, date] | None:
        """The first and last day the unfiled answers of a segment reach."""
        row = self._one(
            "SELECT min(first), max(last) FROM answer WHERE segment = ? AND candles > 0",
            (segment,),
        )
        if row is None or row[0] is None:
            return None
        return date.fromisoformat(row[0]), date.fromisoformat(row[1])

    def unfiled(self, segment: str, name: str | None = None) -> set[Key]:
        """The instruments with candles among the answers that are not filed yet."""
        return set(
            self._db.execute(
                "SELECT DISTINCT segment, security, expiry FROM answer "
                "WHERE segment = ? AND (? IS NULL OR name = ?) AND candles > 0",
                (segment, name, name),
            )
        )

    def packs(self) -> list[Pack]:
        rows = self._db.execute("SELECT pack, sum(odd) FROM answer GROUP BY pack ORDER BY pack")
        return [Pack(*row) for row in rows.fetchall()]

    def packs_of(self, item: Instrument) -> set[str]:
        rows = self._db.execute(
            "SELECT DISTINCT pack FROM answer WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        return {pack for (pack,) in rows}

    def forget(self, pack: str) -> None:
        """Remove answers whose candles are filed. What is held stays known."""
        with self._db:
            self._db.execute("DELETE FROM answer WHERE pack = ?", (pack,))
        self._packs.remove(pack)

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

    def rows(self, item: Instrument, first: date, last: date) -> np.ndarray:
        """The candles of the days asked for; the latest answer wins a minute."""
        places = self._db.execute(
            "SELECT pack, start, size FROM answer WHERE segment = ? AND security = ? "
            "AND expiry = ? AND path = ? AND candles > 0 AND first <= ? AND last >= ? "
            "ORDER BY id DESC",
            (*key_of(item), INTRADAY, last.isoformat(), first.isoformat()),
        )
        found = [_candles_in(decode(self._packs.read(Place(*p)))).rows for p in places]
        if not found:
            return NO_CANDLES
        return _between(merged(found), first, last)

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

    def expired_unheld(self, first: date, before: date) -> list[Instrument]:
        """Contracts whose last day fell in the range and was never answered whole."""
        rows = self._db.execute(
            f"""SELECT {_FIELDS} FROM instrument AS i WHERE expiry >= ? AND expiry < ?
            AND NOT EXISTS (
                SELECT 1 FROM held WHERE held.segment = i.segment
                AND held.security = i.security AND held.expiry = i.expiry
                AND held.upto >= i.expiry)
            AND last_listed = (
                SELECT max(last_listed) FROM instrument AS other
                WHERE other.segment = i.segment AND other.security = i.security)
            ORDER BY segment, security""",
            (first.isoformat(), before.isoformat()),
        )
        return [_instrument(row) for row in rows]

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

    def settle_unserved(self, one: Unserved, *, rescued: bool) -> None:
        """``rescued``: the fallback holds its last day. If not, that day is lost."""
        with self._db:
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

    # --- failures and the day's count -------------------------------------------------

    def note_failure(self, item: Instrument, session: date) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO failure VALUES (?, ?, ?, ?)",
                (*key_of(item), session.isoformat()),
            )

    def failures(self, item: Instrument) -> int:
        """On how many sessions it could not be asked since it last answered."""
        [(count,)] = self._db.execute(
            "SELECT count(*) FROM failure WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        return count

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

    def _one(self, query: str, values: tuple = ()) -> tuple | None:
        return self._db.execute(query, values).fetchone()

    def _learn(self, day: date, listing: Listing, fetched_at: float = 0.0) -> None:
        listed = day.isoformat()
        with self._db:
            self._db.executemany(
                """INSERT INTO instrument VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT DO UPDATE SET
                    flag = excluded.flag,
                    first_listed = min(first_listed, excluded.first_listed),
                    last_listed = max(last_listed, excluded.last_listed)""",
                ((*_columns(item), listed, listed) for item in listing.instruments),
            )
            self._db.execute(
                "INSERT OR REPLACE INTO list VALUES (?, ?, ?)",
                (listed, len(listing.instruments), fetched_at),
            )

    def _index_lists(self) -> None:
        known = {day for (day,) in self._db.execute("SELECT day FROM list")}
        for path in sorted((self.root / LISTS).glob(f"*{_LIST_SUFFIX}")):
            day = path.name.removesuffix(_LIST_SUFFIX)
            if day not in known:
                data = zstandard.ZstdDecompressor().decompress(path.read_bytes())
                self._learn(date.fromisoformat(day), _parsed(data))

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
            if ask.path == INTRADAY and record.whole and unread is None:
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
        upto = max(upto or "", ask.last.isoformat())
        self._db.execute(
            "INSERT OR REPLACE INTO held VALUES (?, ?, ?, ?, ?, ?, ?)",
            (*key, upto, first_stamp, last_day, last_crc),
        )
        self._db.execute(
            "DELETE FROM failure WHERE segment = ? AND security = ? AND expiry = ?", key
        )


def _candles_in(record: Record) -> Candles:
    ask = record.ask
    if record.reply.refusal is not None or ask.path != INTRADAY:
        return Candles(NO_CANDLES)
    found = read_candles(record.reply.text, has_oi=ask.instrument.kind in CONTRACTS)
    # Dhan's word for the end of a range is not trusted: only the days asked count.
    return Candles(_between(found.rows, ask.first, ask.last), found.odd)


def _place(one: Unserved | Instrument) -> tuple[str, str, str, str]:
    return one.segment, one.exchange, one.name, one.expiry.isoformat()


def _parsed(data: bytes) -> Listing:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ListError("the instrument list is not UTF-8 text") from exc
    return read_list(io.StringIO(text))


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


def _columns(item: Instrument) -> tuple:
    return (
        item.exchange,
        item.segment,
        item.security_id,
        item.kind,
        item.name,
        item.series,
        item.expiry.isoformat() if item.expiry else "",
        item.strike_paise,
        item.side,
        item.flag,
    )


def _instrument(row: tuple) -> Instrument:
    exchange, segment, security, kind, name, series, expiry, strike, side, flag = row
    when = date.fromisoformat(expiry) if expiry else None
    return Instrument(exchange, segment, security, kind, name, series, when, strike, side, flag)
