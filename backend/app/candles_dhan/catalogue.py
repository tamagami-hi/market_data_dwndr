"""What Dhan listed, day by day.

A name, a series, a strike and even an expiry can change while an instrument lives, and
change back. So every form is kept with the first and the last day of each unbroken stretch
in which it was listed, and a day is always read as it was.
"""

from __future__ import annotations

import io
import logging
import sqlite3
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

import zstandard

from app.candles_dhan.files import write_whole
from app.candles_dhan.instruments import Instrument, ListError, Listing, read_list

logger = logging.getLogger(__name__)

LISTS = Path("_state") / "dhan" / "lists"
CATALOGUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS instrument (
    exchange TEXT, segment TEXT, security INTEGER, kind TEXT, name TEXT, series TEXT,
    expiry TEXT, strike INTEGER, side TEXT, flag TEXT, first_listed TEXT, last_listed TEXT,
    PRIMARY KEY (segment, security, expiry, name, series, strike, side, first_listed)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS instrument_line ON instrument (segment, name);
CREATE INDEX IF NOT EXISTS instrument_expiry ON instrument (expiry);
CREATE INDEX IF NOT EXISTS instrument_name ON instrument (name, exchange);
CREATE TABLE IF NOT EXISTS list (
    day TEXT PRIMARY KEY, instruments INTEGER, fetched_at REAL
) WITHOUT ROWID;
"""
FIELDS = "exchange, segment, security, kind, name, series, expiry, strike, side, flag"

Key = tuple[str, int, str]

_INCOMING = """
CREATE TEMP TABLE incoming (
    exchange TEXT, segment TEXT, security INTEGER, kind TEXT, name TEXT, series TEXT,
    expiry TEXT, strike INTEGER, side TEXT, flag TEXT,
    PRIMARY KEY (segment, security, expiry, name, series, strike, side)
) WITHOUT ROWID
"""
_SAME_FORM = " AND ".join(
    f"new.{column} = instrument.{column}"
    for column in ("segment", "security", "expiry", "name", "series", "strike", "side")
)

_LIST_SUFFIX = ".csv.zst"
_LIST_LEVEL = 12
# A list this much shorter than what is left of the last one was cut on its way.
_LEAST_OF_LAST_LIST = 0.5


def key_of(item: Instrument) -> Key:
    return item.segment, item.security_id, item.expiry.isoformat() if item.expiry else ""


class Catalogue:
    """The lists' half of the store. ``Store`` brings the database and the folder."""

    root: Path
    _db: sqlite3.Connection

    def save_list(self, day: date, data: bytes, *, fetched_at: float = 0.0) -> Listing:
        """Keep the list of ``day`` as it came and learn its instruments."""
        listing = _parsed(data)
        [(alive,)] = self._db.execute(
            "SELECT count(*) FROM instrument WHERE (expiry = '' OR expiry >= ?) "
            "AND last_listed = (SELECT max(day) FROM list)",
            (day.isoformat(),),
        )
        if len(listing.instruments) < alive * _LEAST_OF_LAST_LIST:
            raise ListError(
                f"the list holds {len(listing.instruments)} instruments, "
                f"and {alive} of the last one have not expired"
            )
        self._learn(day, listing, fetched_at)
        packed = zstandard.ZstdCompressor(level=_LIST_LEVEL).compress(data)
        write_whole(self.root / LISTS / f"{day}{_LIST_SUFFIX}", packed)
        return listing

    def first_list(self) -> date | None:
        [(day,)] = self._db.execute("SELECT min(day) FROM list")
        return date.fromisoformat(day) if day else None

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
        rows = self._db.execute(
            f"""SELECT {FIELDS} FROM instrument AS i
            WHERE (:segment IS NULL OR segment = :segment) AND (:name IS NULL OR name = :name)
            AND first_listed <= :since AND (expiry = '' OR expiry >= :day) AND (
                last_listed >= :known OR (expiry = :day AND NOT EXISTS (
                    SELECT 1 FROM instrument AS other
                    WHERE other.segment = i.segment AND other.security = i.security
                    AND other.last_listed >= :known AND other.first_listed <= :since)))
            ORDER BY segment, security, expiry""",
            {
                "since": max(day.isoformat(), first),
                "known": min(day.isoformat(), newest),
                "day": day.isoformat(),
                "segment": segment,
                "name": name,
            },
        )
        return [instrument_of(row) for row in rows]

    def forms(self, key: Key) -> list[tuple[Instrument, date]]:
        """Every form an instrument was listed in, each with the first day of its stretch."""
        rows = self._db.execute(
            f"SELECT {FIELDS}, first_listed FROM instrument "
            "WHERE segment = ? AND security = ? AND expiry = ? ORDER BY first_listed, last_listed",
            key,
        )
        return [(instrument_of(row[:-1]), date.fromisoformat(row[-1])) for row in rows]

    def expiries(self, exchange: str, name: str, kinds: Iterable[str]) -> list[date]:
        """The expiries of an underlying, past ones among them.

        A date that left the lists before it came, while the underlying stayed, was moved by
        the exchange and never was one.
        """
        wanted = tuple(sorted(kinds))
        marks = ", ".join("?" * len(wanted))
        rows = self._db.execute(
            f"""WITH line AS (
                SELECT expiry, max(last_listed) AS last FROM instrument
                WHERE exchange = ? AND name = ? AND kind IN ({marks}) AND expiry != ''
                GROUP BY expiry)
            SELECT expiry FROM line WHERE last = (SELECT max(last) FROM line)
            OR last >= coalesce((SELECT max(day) FROM list WHERE day < line.expiry), '')
            ORDER BY expiry""",
            (exchange, name, *wanted),
        )
        return [date.fromisoformat(expiry) for (expiry,) in rows]

    def first_listed(self, item: Instrument) -> date | None:
        """The first day it can have candles that are not held under another form.

        ``None`` when it was on the very first list: since when it exists is not known.
        """
        [(first_list,)] = self._db.execute("SELECT min(day) FROM list")
        row = self._one(
            "SELECT min(first_listed) FROM instrument "
            "WHERE segment = ? AND security = ? AND expiry = ?",
            key_of(item),
        )
        if row is None or row[0] is None or row[0] == first_list:
            return None
        listed = date.fromisoformat(row[0])
        before = self._one(
            """SELECT i.first_listed, held.upto FROM instrument AS i
            LEFT JOIN held USING (segment, security, expiry)
            WHERE i.segment = ? AND i.security = ? AND i.expiry != ? AND i.name = ?
            AND i.strike = ? AND i.side = ? AND i.kind = ? AND i.expiry >= ?
            ORDER BY i.last_listed DESC LIMIT 1""",
            (*key_of(item), item.name, item.strike_paise, item.side, item.kind, row[0]),
        )
        if before is None:
            return listed
        # The same contract under the expiry it had before the exchange moved it.
        if before[1]:
            return min(listed, date.fromisoformat(before[1]) + timedelta(days=1))
        return None if before[0] == first_list else date.fromisoformat(before[0])

    def _one(self, query: str, values: tuple = ()) -> tuple | None:
        return self._db.execute(query, values).fetchone()

    def _learn(self, day: date, listing: Listing, fetched_at: float = 0.0) -> None:
        """A form that was on the list before goes on; any other begins a stretch today."""
        listed = day.isoformat()
        with self._db:
            [(before,)] = self._db.execute("SELECT max(day) FROM list WHERE day < ?", (listed,))
            self._take_back(listed, before)
            self._db.execute(_INCOMING)
            self._db.executemany(
                f"INSERT INTO incoming VALUES ({', '.join('?' * 10)})",
                (_columns(item) for item in listing.instruments),
            )
            self._db.execute(
                f"""UPDATE instrument SET last_listed = ? WHERE last_listed >= ? AND EXISTS (
                SELECT 1 FROM incoming AS new WHERE {_SAME_FORM})""",
                (listed, before or listed),
            )
            self._db.execute(
                f"""INSERT INTO instrument SELECT new.*, ?, ? FROM incoming AS new
                WHERE NOT EXISTS (SELECT 1 FROM instrument
                    WHERE {_SAME_FORM} AND instrument.last_listed = ?)
                ON CONFLICT DO UPDATE SET last_listed = excluded.last_listed""",
                (listed, listed, listed),
            )
            self._db.execute("DROP TABLE incoming")
            self._db.execute(
                "INSERT OR REPLACE INTO list VALUES (?, ?, ?)",
                (listed, len(listing.instruments), fetched_at),
            )

    def _take_back(self, listed: str, before: str | None) -> None:
        """Undo an earlier list of the same day, but for what expires on it: the evening's
        list may have dropped that already. A form that began today keeps its row, on no
        list any more, for the answers it may have."""
        self._db.execute(
            "UPDATE instrument SET last_listed = CASE WHEN first_listed = ? THEN '' ELSE ? END "
            "WHERE last_listed = ? AND expiry != ?",
            (listed, before or "", listed, listed),
        )

    def _index_lists(self) -> None:
        known = {day for (day,) in self._db.execute("SELECT day FROM list")}
        for path in sorted((self.root / LISTS).glob(f"*{_LIST_SUFFIX}")):
            day = path.name.removesuffix(_LIST_SUFFIX)
            if day in known:
                continue
            try:
                data = zstandard.ZstdDecompressor().decompress(path.read_bytes())
                self._learn(date.fromisoformat(day), _parsed(data))
            except (ListError, ValueError, zstandard.ZstdError) as exc:
                logger.warning("the kept list %s cannot be read: %s", path.name, exc)


def _parsed(data: bytes) -> Listing:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ListError("the instrument list is not UTF-8 text") from exc
    return read_list(io.StringIO(text))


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


def instrument_of(row: tuple) -> Instrument:
    exchange, segment, security, kind, name, series, expiry, strike, side, flag = row
    when = date.fromisoformat(expiry) if expiry else None
    return Instrument(exchange, segment, security, kind, name, series, when, strike, side, flag)
