"""Asks for the expiries Dhan stopped serving on their last evening (see ``rolling``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app.candles_dhan.asker import Job
from app.candles_dhan.client import Ask
from app.candles_dhan.instruments import CASH_SEGMENT, INDEX_SEGMENT, Instrument
from app.candles_dhan.names import spot_index
from app.candles_dhan.order import Phase
from app.candles_dhan.rolling import offsets_of, strikes_of
from app.candles_dhan.store import Unserved

if TYPE_CHECKING:
    from app.candles_dhan.run import Run

# Dhan prepares this data after the expiry, how soon is not known: tried for a week.
TRY_DAYS = 7


def ask_unserved(run: Run) -> None:
    for one in run.store.unserved():
        if _ask(run, one):
            run.store.settle_unserved(one, rescued=True)
            run.note(f"{one.title}: its last day comes from Dhan's data by distance from the money")
        elif run.report.session >= one.expiry + timedelta(days=TRY_DAYS):
            run.store.settle_unserved(one, rescued=False)
            run.note(f"{one.title}: its last day is lost; Dhan never gave it")


def _ask(run: Run, one: Unserved) -> bool:
    listed = run.store.instruments(one.expiry)
    option = next(
        (
            i
            for i in listed
            if (i.segment, i.name, i.expiry) == (one.segment, one.name, one.expiry) and i.is_option
        ),
        None,
    )
    underlying = _underlying(listed, one)
    if option is None or underlying is None:
        return False
    first, *others = [
        _job(replace(option, side=side), underlying, offset, one.expiry)
        for offset in offsets_of(option)
        for side in ("CE", "PE")
    ]
    run.ask(Phase.LATE, [first])
    if not _holds(run, one):
        return False
    run.ask(Phase.LATE, others)
    return True


def _job(option: Instrument, underlying: int, offset: int, day: date) -> Job:
    ask = Ask.rolling(option, underlying_id=underlying, offset=offset, day=day)
    return Job(option, (ask,))


def _holds(run: Run, one: Unserved) -> bool:
    records = run.store.rolling(one.segment, one.name, one.expiry)
    return bool(strikes_of((r.reply.text for r in records), one.expiry).rows)


def _underlying(listed: list[Instrument], one: Unserved) -> int | None:
    """Dhan's own id of the index or NSE stock. A BSE stock's is not in what the job keeps."""
    spot = spot_index(one.exchange, one.name)
    for item in listed:
        if item.segment == INDEX_SEGMENT and (item.exchange, item.name) == (one.exchange, spot):
            return item.security_id
        if item.segment == CASH_SEGMENT and (item.exchange, item.name) == (one.exchange, one.name):
            return item.security_id
    return None
