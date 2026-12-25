"""The kept answers of one day, read while the job goes on asking.

The store belongs to the job, which writes it all evening. This opens the same store to read
alone: the database in SQLite's own read-only mode, no lock taken, nothing repaired, nothing
marked as done. It shows only the answers that reach the one day, so that the writers of the
day files make that day and no other.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from urllib.parse import quote

from app.candles_dhan.catalogue import Key
from app.candles_dhan.client import INTRADAY
from app.candles_dhan.instruments import MCX_SEGMENT, Instrument
from app.candles_dhan.packs import Packs
from app.candles_dhan.store import STATE, WORK, Line, Store, StoreError, Unserved

# The job's own writes are short; a read waits for them rather than fail.
_BUSY_SECONDS = 30.0
_REACHES = "first <= ? AND last >= ? AND id > ?"


class DayView(Store):
    def __init__(self, root: Path, day: date, *, after: int = 0, with_mcx: bool = True) -> None:
        """``after``: the last answer an earlier look has filed already. ``with_mcx``: whether
        MCX's day is over; before that its answers hold half a day."""
        self.root = root
        self.day = day
        self._after = after
        self.with_mcx = with_mcx
        # What the writers would have told the store.
        self.lacking_titles: list[str] = []
        self._packs = Packs(root / WORK)
        path = root / STATE / "store.sqlite"
        try:
            self._db = sqlite3.connect(
                f"file:{quote(str(path))}?mode=ro", uri=True, timeout=_BUSY_SECONDS
            )
            [(newest,)] = self._db.execute("SELECT max(id) FROM answer")
        except sqlite3.Error as exc:
            raise StoreError(f"the job's store in {root} cannot be read ({exc})") from exc
        self.newest_answer: int = newest or 0

    def close(self) -> None:
        self._packs.close()
        self._db.close()

    # --- the one day ------------------------------------------------------------------------

    @property
    def _span(self) -> tuple[str, str, int]:
        return f"{self.day}", f"{self.day}", self._after

    def lines(self) -> list[Line]:
        rows = self._db.execute(
            f"SELECT DISTINCT segment, name FROM answer WHERE expiry != '' AND {_REACHES} "
            "AND (candles > 0 OR path != ?) ORDER BY segment, name",
            (*self._span, INTRADAY),
        ).fetchall()
        return [
            Line(segment, name, self.day, self.day)
            for segment, name in rows
            if self.with_mcx or segment != MCX_SEGMENT
        ]

    def unfiled(self, segment: str, name: str | None = None) -> list[Key]:
        rows = self._db.execute(
            "SELECT DISTINCT segment, security, expiry FROM answer "
            f"WHERE segment = ? AND (? IS NULL OR name = ?) AND candles > 0 AND {_REACHES} "
            "ORDER BY expiry, security",
            (segment, name, name, *self._span),
        )
        return rows.fetchall()

    def fallbacks(self) -> list[Unserved]:
        return [one for one in super().fallbacks() if one.expiry == self.day]

    def changed(self) -> list[tuple[Instrument, date]]:
        """Of the days a later answer gave differently, this one alone."""
        keys = self._db.execute(
            "SELECT segment, security, expiry FROM changed WHERE day = ?", (f"{self.day}",)
        ).fetchall()
        forms = (self.forms(key) for key in keys)
        return [(listed[-1][0], self.day) for listed in forms if listed]

    # --- what the writers tell the store: heard, and never written ----------------------------

    def settle_changed(self, settled: Iterable[tuple[Instrument, date]]) -> None:
        """The job has still to write them into its own files."""

    def note_lacking(self, items: Iterable[tuple[Instrument, str]], day: date) -> None:
        self.lacking_titles += [title for _, title in items]

    def note_lost(self, what: str, day: date, words: str) -> None:
        """What is late here is not lost: the job's own report counts that."""

    def note_found(self, what: str) -> None:
        """The same."""
