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
            run.store.settle_unserved(one, rescued=True, near=_near(run, one))
            run.note(f"{one.title}: its last day comes from Dhan's data by distance from the money")
        elif run.report.session >= one.expiry + timedelta(days=TRY_DAYS):
            run.store.settle_unserved(one, rescued=False)
            run.note(f"{one.title}: its last day is lost; Dhan never gave it")


def _near(run: Run, one: Unserved) -> list[Instrument]:
    """The contracts that have a candle in the answers by distance from the money."""
    records = run.store.rolling(one.segment, one.name, one.expiry)
    strikes = strikes_of([record.reply.text for record in records], one.expiry).rows
    return [
        item
        for item in run.store.instruments(one.expiry, one.segment, one.name)
        if item.expiry == one.expiry and (item.strike_paise, item.side) in strikes
    ]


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
    jobs = [
        _job(replace(option, side=side), underlying, offset, one.expiry)
        for offset in offsets_of(option)
        for side in ("CE", "PE")
    ]
    if not _answered(run, one):
        run.ask(Phase.LATE, jobs[:1])
        if not _answered(run, one):
            return False
    run.ask(Phase.LATE, _missing(run, one, jobs))
    return not _missing(run, one, jobs)


def _job(option: Instrument, underlying: int, offset: int, day: date) -> Job:
    ask = Ask.rolling(option, underlying_id=underlying, offset=offset, day=day)
    return Job(option, (ask,))


def _missing(run: Run, one: Unserved, jobs: list[Job]) -> list[Job]:
    answered = _answered(run, one)
    return [job for job in jobs if _distance(job.asks[0]) not in answered]


def _answered(run: Run, one: Unserved) -> set[tuple[str, str]]:
    """The distances answered since Dhan has the day; before that an answer means nothing."""
    records = run.store.rolling(one.segment, one.name, one.expiry)
    for at, record in enumerate(records):
        if strikes_of([record.reply.text], one.expiry).rows:
            return {_distance(later.ask) for later in records[at:]}
    return set()


def _distance(ask: Ask) -> tuple[str, str]:
    return ask.body["strike"], ask.body["drvOptionType"]


def _underlying(listed: list[Instrument], one: Unserved) -> int | None:
    """Dhan's own id of the index or NSE stock. A BSE stock's is not in what the job keeps."""
    spot = spot_index(one.exchange, one.name)
    for item in listed:
        if item.segment == INDEX_SEGMENT and (item.exchange, item.name) == (one.exchange, spot):
            return item.security_id
        if item.segment == CASH_SEGMENT and (item.exchange, item.name) == (one.exchange, one.name):
            return item.security_id
    return None
