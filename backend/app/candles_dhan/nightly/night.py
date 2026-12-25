"""One day's files, written by the job's own writers into the side folder."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.candles_dhan.book import Book
from app.candles_dhan.build import DayBuilder
from app.candles_dhan.catalogue import Key, key_of
from app.candles_dhan.instruments import INDEX, MCX_SEGMENT
from app.candles_dhan.ist import DAY
from app.candles_dhan.names import index_names
from app.candles_dhan.nightly.against import Asked
from app.candles_dhan.nightly.view import DayView
from app.candles_dhan.shelf import Shelf
from app.candles_dhan.store import NOTHING, Held


@dataclass(frozen=True)
class Night:
    """What the writers did, and what they were still waiting for."""

    # The newest answer that is in the files: the next look goes on after it.
    upto: int
    with_mcx: bool
    waiting: tuple[str, ...]
    lacking: tuple[str, ...]
    notes: tuple[str, ...]
    seconds: float
    # By symbol, whether Dhan has answered for the day. Every instrument it listed is here.
    answered: dict[str, bool]
    is_before_the_lists: bool
    # Listed contracts that expired on the day, and those whose last day Dhan did not answer.
    expired: int = 0
    unserved: tuple[str, ...] = ()

    @property
    def awaited(self) -> frozenset[str]:
        """The titles of the files that wait: ``CHAIN NSE IDEA 2026 2026-12-28: 3 not …``."""
        return frozenset(one.split(":", 1)[0] for one in self.waiting)

    def asked(self, symbol: str) -> Asked:
        """Of a contract that is in FYERS' file alone."""
        if symbol in self.answered:
            return Asked.ANSWERED if self.answered[symbol] else Asked.NOT_YET
        return Asked.TOO_OLD if self.is_before_the_lists else Asked.NOT_LISTED


def write_night(
    root: Path,
    into: Path,
    day: date,
    *,
    after: int = 0,
    with_mcx: bool = True,
    clock: Callable[[], float] = time.time,
    say: Callable[[str], None] = lambda text: None,
) -> Night:
    """Write or bring up to date the files of ``day`` in ``into``. ``root`` is only read."""
    began = clock()
    with DayView(root, day, after=after, with_mcx=with_mcx) as view:
        # The job goes on asking meanwhile. What it answers from here on may miss the files, so
        # it must not count as answered: Dhan would seem to lack it.
        held = view.held_all()
        builder = DayBuilder(view, into, since=day, keep_answers=True, clock=clock, say=say)
        mcx_day = day if with_mcx else day - DAY
        builder.build(day, mcx_day)
        notes = builder.settle(day, mcx_day)
        first = view.first_list()
        answered, expired = _answered(view, held, into, day)
        return Night(
            upto=view.newest_answer,
            with_mcx=with_mcx,
            waiting=tuple(builder.waiting),
            lacking=tuple(view.lacking_titles),
            notes=tuple(notes),
            seconds=clock() - began,
            answered=answered,
            is_before_the_lists=first is None or day < first,
            expired=len(expired),
            unserved=tuple(sorted(symbol for symbol in expired if not answered[symbol])),
        )


def _answered(
    view: DayView, held: dict[Key, Held], into: Path, day: date
) -> tuple[dict[str, bool], list[str]]:
    """Whether each listed instrument is held to the end of the day, and which expired on it."""
    book = Book(view, Shelf(into))
    found, expired = {}, []
    for item in view.instruments(day):
        if item.kind == INDEX and (item.exchange, item.name) not in index_names():
            continue
        symbol = book.entry(item).symbol
        found[symbol] = (held.get(key_of(item), NOTHING).to or date.min) >= day
        if item.expiry == day and (view.with_mcx or item.segment != MCX_SEGMENT):
            expired.append(symbol)
    return found, expired
