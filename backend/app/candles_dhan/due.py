"""What is due at a moment, from the lists and from what is held."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta

from app.candles_dhan.catalogue import key_of
from app.candles_dhan.instruments import INDEX, MCX_SEGMENT, Instrument
from app.candles_dhan.names import index_names
from app.candles_dhan.order import Phase, Work, plan
from app.candles_dhan.sessions import MCX_OVER, OPENS, Sessions
from app.candles_dhan.store import GIVEN_UP_AFTER, NOTHING, Store

# How long a contract that expired unheld is still asked for.
LATE_DAYS = 7


def due_works(
    store: Store, sessions: Sessions, now: datetime, *, early_done: date | None = None
) -> list[Work]:
    """The works of a run that starts now. ``early_done``: the evening whose expiring MCX
    contracts were already asked."""
    session, mcx_day = sessions.last_closed(now), sessions.last_mcx_closed(now)
    today = now.date()
    is_mcx_evening = sessions.is_mcx_day(today) and OPENS <= now.time() < MCX_OVER
    return plan(
        _listed(store, session, mcx_day),
        store.held_all(),
        session=session,
        mcx_day=mcx_day,
        evening_of=today if is_mcx_evening and early_done != today else None,
        finish=sessions.is_before_a_break(session),
        late=late_contracts(store, session, mcx_day),
    )


def done_already(
    store: Store,
    sessions: Sessions,
    now: datetime,
    only: Callable[[Work], Work | None] = lambda work: work,
) -> dict[Phase, tuple[int, int]]:
    """By phase, how many instruments are held to the evening's day already, and how many of
    them ever had a candle. It is read from the store, so a restart does not forget it.

    MCX's day of an evening is over near midnight. Until then what is held of MCX is the day
    before, which is no part of this evening.
    """
    session, mcx_day = sessions.last_closed(now), sessions.last_mcx_closed(now)
    everything = plan(
        _listed(store, session, mcx_day),
        {},
        session=session,
        mcx_day=mcx_day,
        evening_of=None,
        finish=True,
    )
    held = store.held_all()
    found: dict[Phase, tuple[int, int]] = {}
    for work in everything:
        narrowed = only(work)
        if narrowed is None or work.through < session:
            continue
        known = [held.get(key_of(item), NOTHING) for item in narrowed.items]
        there = [one for one in known if one.to is not None and one.to >= work.through]
        done, with_candles = found.get(work.phase, (0, 0))
        traded = sum(one.last_day is not None for one in there)
        found[work.phase] = done + len(there), with_candles + traded
    return found


def _listed(store: Store, session: date, mcx_day: date) -> list[Instrument]:
    return [
        *(i for i in store.instruments(session) if i.segment != MCX_SEGMENT and is_named(i)),
        *(i for i in store.instruments(mcx_day) if i.segment == MCX_SEGMENT),
    ]


def is_named(item: Instrument) -> bool:
    """An index without a spelling has no file to go to, so it is not asked for."""
    return item.kind != INDEX or (item.exchange, item.name) in index_names()


def lost_contracts(store: Store, session: date, mcx_day: date) -> list[Instrument]:
    """Contracts whose last day was never answered and is not asked for any more."""
    still = {key_of(item) for item in late_contracts(store, session, mcx_day)}
    first = min(session, mcx_day) - timedelta(days=2 * LATE_DAYS)
    return [
        item
        for item in store.expired_unheld(first, max(session, mcx_day))
        if item.expiry < (mcx_day if item.segment == MCX_SEGMENT else session)
        and key_of(item) not in still
        and not (item.is_option and store.is_rescued(item))
    ]


def late_contracts(store: Store, session: date, mcx_day: date) -> list[Instrument]:
    """Contracts that expired unheld and are still asked for."""
    first = min(session, mcx_day) - timedelta(days=LATE_DAYS)
    return [
        i
        for i in store.expired_unheld(first, max(session, mcx_day), given_up_after=GIVEN_UP_AFTER)
        if i.expiry < (mcx_day if i.segment == MCX_SEGMENT else session)
    ]
