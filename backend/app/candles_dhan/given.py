"""The days for which Dhan has given a future's candles, for as long as the job lives.

An answer is removed once it is filed, and the files hold FYERS' contracts as well. So this is
remembered apart: without it nobody could say which days of a future are still missing.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator
from datetime import date

import numpy as np

from app.candles_dhan.catalogue import Key
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.ist import DAY_SECONDS, OFFSET_SECONDS, ist_day

GIVEN_SCHEMA = """
CREATE TABLE IF NOT EXISTS given (
    segment TEXT, security INTEGER, expiry TEXT, day TEXT,
    PRIMARY KEY (segment, security, expiry, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS reach (
    segment TEXT, security INTEGER, expiry TEXT, first TEXT, is_whole INTEGER,
    PRIMARY KEY (segment, security, expiry)
) WITHOUT ROWID;
"""
# ``PRAGMA user_version`` of a store whose older answers were gone through for this.
_LEARNED = 1
_ONE = "segment = ? AND security = ? AND expiry = ?"


def by_day(rows: np.ndarray) -> Iterator[tuple[date, np.ndarray]]:
    """Ascending candles, day by day."""
    numbers = (rows["stamp"] + OFFSET_SECONDS) // DAY_SECONDS
    for number in np.unique(numbers):
        mine = rows[numbers == number]
        yield ist_day(int(mine["stamp"][0])), mine


def days_of(rows: np.ndarray) -> set[date]:
    """The days on which there is a candle."""
    numbers = (rows["stamp"] + OFFSET_SECONDS) // DAY_SECONDS
    _, first = np.unique(numbers, return_index=True)
    return {ist_day(stamp) for stamp in rows["stamp"][first].tolist()}


class Given:
    """The part of the store that remembers them. ``Store`` brings the database."""

    _db: sqlite3.Connection

    def given(self, key: Key) -> set[date]:
        rows = self._db.execute(f"SELECT day FROM given WHERE {_ONE}", key)
        return {date.fromisoformat(day) for (day,) in rows}

    def market_days(self, segment: str) -> list[date]:
        """The days on which any future of the segment has a candle, in order."""
        rows = self._db.execute(
            "SELECT DISTINCT day FROM given WHERE segment = ? ORDER BY day", (segment,)
        )
        return [date.fromisoformat(day) for (day,) in rows]

    def first_days(self, segment: str) -> dict[date, date]:
        """For each expiry the first day on which one of its futures has a candle: the
        busiest trades from the day they are all listed."""
        rows = self._db.execute(
            "SELECT expiry, min(day) FROM given WHERE segment = ? GROUP BY expiry", (segment,)
        )
        return {date.fromisoformat(expiry): date.fromisoformat(day) for expiry, day in rows}

    def reached(self, key: Key) -> tuple[date, bool] | None:
        """The first day a future was asked for, and whether it has none before that."""
        row = self._db.execute(f"SELECT first, is_whole FROM reach WHERE {_ONE}", key).fetchone()
        return (date.fromisoformat(row[0]), bool(row[1])) if row else None

    def note_reached(self, key: Key, first: date, *, is_whole: bool = False) -> None:
        with self._db:
            self._reach(key, first, is_whole)

    def learn_given(self) -> None:
        """Once: what the answers of before this was remembered hold."""
        [(version,)] = self._db.execute("PRAGMA user_version")
        if version >= _LEARNED:
            return
        futures = self._db.execute(
            "SELECT a.segment, a.security, a.expiry, min(a.first) FROM answer AS a "
            "WHERE a.expiry != '' AND EXISTS (SELECT 1 FROM instrument AS i "
            "WHERE i.segment = a.segment AND i.security = a.security AND i.expiry = a.expiry "
            "AND i.side = '') GROUP BY a.segment, a.security, a.expiry"
        ).fetchall()
        for *key, first in futures:
            days = days_of(self.rows_of(tuple(key)))
            with self._db:
                self._give(tuple(key), days)
                self._reach(tuple(key), date.fromisoformat(first), False)
        self._db.execute(f"PRAGMA user_version = {_LEARNED}")

    def _note_given(self, item: Instrument, key: Key, first: date, rows: np.ndarray) -> set[date]:
        """Within the answer's own transaction. Returns the days that are new."""
        if not item.is_future:
            return set()
        self._reach(key, first, False)
        new = days_of(rows) - self.given(key) if len(rows) else set()
        self._give(key, new)
        return new

    def _forget_given(self, pack: str) -> None:
        """The answers of ``pack`` are gone from the disk: their days are asked for again."""
        for table in ("given", "reach"):
            self._db.execute(
                f"DELETE FROM {table} WHERE (segment, security, expiry) IN "
                "(SELECT segment, security, expiry FROM answer WHERE pack = ?)",
                (pack,),
            )

    def _give(self, key: Key, days: Iterable[date]) -> None:
        self._db.executemany(
            "INSERT OR IGNORE INTO given VALUES (?, ?, ?, ?)",
            [(*key, day.isoformat()) for day in days],
        )

    def _reach(self, key: Key, first: date, is_whole: bool) -> None:
        self._db.execute(
            "INSERT INTO reach VALUES (?, ?, ?, ?, ?) ON CONFLICT DO UPDATE SET "
            "first = min(first, excluded.first), is_whole = max(is_whole, excluded.is_whole)",
            (*key, first.isoformat(), int(is_whole)),
        )
