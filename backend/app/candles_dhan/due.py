"""What is due at a moment, from the lists and from what is held."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from app.candles_dhan.instruments import MCX_SEGMENT, Instrument
from app.candles_dhan.order import Work, plan
from app.candles_dhan.sessions import MCX_OVER, OPENS, SATURDAY, Sessions
from app.candles_dhan.store import Store

# How long a contract that expired unheld is still asked for.
LATE_DAYS = 7


def due_works(
    store: Store, sessions: Sessions, now: datetime, *, early_done: date | None = None
) -> list[Work]:
    """The works of a run that starts now. ``early_done``: the evening whose expiring MCX
    contracts were already asked."""
    session, mcx_day = sessions.last_closed(now), sessions.last_mcx_closed(now)
    today = now.date()
    is_mcx_evening = today.weekday() < SATURDAY and OPENS <= now.time() < MCX_OVER
    return plan(
        [
            *(i for i in store.instruments(session) if i.segment != MCX_SEGMENT),
            *(i for i in store.instruments(mcx_day) if i.segment == MCX_SEGMENT),
        ],
        store.held_all(),
        session=session,
        mcx_day=mcx_day,
        evening_of=today if is_mcx_evening and early_done != today else None,
        finish=sessions.is_before_a_break(session),
        late=_late(store, session, mcx_day),
    )


def _late(store: Store, session: date, mcx_day: date) -> Iterable[Instrument]:
    first = min(session, mcx_day) - timedelta(days=LATE_DAYS)
    return [
        i
        for i in store.expired_unheld(first, max(session, mcx_day))
        if i.expiry < (mcx_day if i.segment == MCX_SEGMENT else session)
    ]
