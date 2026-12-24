"""Whether a week is complete, counted from what was listed and what is held.

Monday to Friday ask what cannot wait; the weekend finishes the rest. This says whether it
did: how many instruments were due, how many are held to their last day of the week, and
why the others are not. It is counted afresh each time and never remembered.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.candles_dhan.catalogue import key_of
from app.candles_dhan.due import is_named, late_contracts
from app.candles_dhan.instruments import INDEX, MCX_SEGMENT, Instrument
from app.candles_dhan.ist import DAY, IST
from app.candles_dhan.sessions import QUIET_FROM, Sessions
from app.candles_dhan.store import NOTHING, Store

NOT_ASKED = "not asked yet"
NO_ANSWER = "did not answer"
ONCE_MORE = "expired, asked for once more"
GONE = "expired and gone"
SOON_DAYS = 7
_WEEK = timedelta(days=7)


@dataclass(frozen=True)
class Week:
    monday: date
    # The last days that are due, for NSE and BSE and for MCX.
    through: date
    mcx_through: date
    due: int
    held: int
    # Options whose last day came by distance from the money, once Dhan had dropped them.
    near_the_money: int = 0
    # Why, then what kind, then how many.
    missing: dict[str, dict[str, int]] = field(default_factory=dict)
    waiting: tuple[str, ...] = ()
    # Contracts that expire within a week, and how many of them are behind.
    soon: tuple[int, int] = (0, 0)
    # The job's first list, when it is younger than the week.
    since: date | None = None
    # Whether its weekend has passed, which ends on Monday when the job goes quiet.
    is_over: bool = False

    @property
    def is_finished(self) -> bool:
        """Whether nothing is left that asking could still bring."""
        return not self.waiting and not self.missing.keys() - {GONE}

    @property
    def is_complete(self) -> bool:
        return self.is_finished and not self.missing and not self.near_the_money


def week_of(
    store: Store, sessions: Sessions, now: datetime, *, waiting: Iterable[str] = ()
) -> Week:
    """The week of the last trading day that is over."""
    session = sessions.last_closed(now)
    return _count(store, sessions, now, session, sessions.last_mcx_closed(now), waiting)


def last_weeks(
    store: Store, sessions: Sessions, now: datetime, *, waiting: Iterable[str] = ()
) -> list[Week]:
    """This week, and the one before it if the job was there."""
    this = week_of(store, sessions, now, waiting=waiting)
    sunday, first = this.monday - DAY, store.first_list()
    days = [sunday - timedelta(days=back) for back in range(7)]
    session = next(filter(sessions.is_trading_day, days), None)
    mcx_day = next(filter(sessions.is_mcx_day, days), None)
    if session is None or mcx_day is None or first is None or first > session:
        return [this]
    return [_count(store, sessions, now, session, mcx_day, ()), this]


def _count(
    store: Store,
    sessions: Sessions,
    now: datetime,
    session: date,
    mcx_day: date,
    waiting: Iterable[str],
) -> Week:
    monday, first = session - timedelta(days=session.weekday()), store.first_list()
    over, mcx_over = sessions.last_closed(now), sessions.last_mcx_closed(now)
    late = {key_of(item) for item in late_contracts(store, over, mcx_over)}
    held, failed, rescued = store.held_all(), store.failed(), store.near()
    missing: dict[str, Counter[str]] = defaultdict(Counter)
    due = near = soon = behind = 0
    for item, last in _due(store, monday, session, mcx_day):
        due += 1
        through = mcx_day if item.segment == MCX_SEGMENT else session
        to = held.get(key_of(item), NOTHING).to
        is_held = to is not None and to >= last
        if item.expiry is not None and through < item.expiry <= through + _WEEK:
            soon += 1
            behind += not is_held
        if is_held:
            continue
        if key_of(item) in rescued:
            near += 1
        elif item.expiry and item.expiry < (mcx_over if item.segment == MCX_SEGMENT else over):
            missing[ONCE_MORE if key_of(item) in late else GONE][_kind(item)] += 1
        else:
            missing[NO_ANSWER if key_of(item) in failed else NOT_ASKED][_kind(item)] += 1
    return Week(
        monday,
        session,
        mcx_day,
        due,
        due - near - sum(sum(kinds.values()) for kinds in missing.values()),
        near,
        {why: dict(kinds) for why, kinds in missing.items()},
        tuple(waiting),
        (soon, behind),
        first if first is not None and first > monday else None,
        now >= datetime.combine(monday + _WEEK, QUIET_FROM, IST),
    )


def _due(
    store: Store, monday: date, session: date, mcx_day: date
) -> Iterable[tuple[Instrument, date]]:
    """Every instrument of the week, and the last day of it that it should be held to."""
    for item in store.expired(monday, max(session, mcx_day)):
        if item.expiry < (mcx_day if item.segment == MCX_SEGMENT else session):
            yield item, item.expiry
    for item in store.instruments(session):
        if item.segment != MCX_SEGMENT and is_named(item):
            yield item, session
    for item in store.instruments(mcx_day, MCX_SEGMENT):
        yield item, mcx_day


def _kind(item: Instrument) -> str:
    if item.expiry is not None:
        return f"{item.exchange} {'futures' if item.is_future else 'options'}"
    return f"{item.exchange} {'indices' if item.kind == INDEX else 'shares'}"


# --- in words ---------------------------------------------------------------------------------


def as_json(week: Week) -> dict:
    return {
        "monday": str(week.monday),
        "through": str(week.through),
        "mcx_through": str(week.mcx_through),
        "state": _state(week),
        "due": week.due,
        "held": week.held,
        "near_the_money": week.near_the_money,
        "missing": week.missing,
        "waiting_files": len(week.waiting),
        "soon": list(week.soon),
        "since": str(week.since) if week.since else None,
    }


def text_of(kept: dict) -> str:
    """``kept`` is what ``as_json`` gave. Short: it is read on a phone."""
    monday, through, mcx = (
        date.fromisoformat(kept[k]) for k in ("monday", "through", "mcx_through")
    )
    lines = [
        f"Week of {_day(monday)}, to {through:%A} {through.day} (MCX to {mcx:%A} {mcx.day}): "
        f"{kept['held']:,} of {kept['due']:,} instruments held. {kept['state']}"
    ]
    for why, kinds in kept["missing"].items():
        lines.append(f"  {why}: {', '.join(f'{count:,} {kind}' for kind, count in kinds.items())}")
    if kept["near_the_money"]:
        lines.append(f"  held only near the money: {kept['near_the_money']:,}")
    if kept["waiting_files"]:
        lines.append(f"  files that wait for an answer: {kept['waiting_files']:,}")
    soon, behind = kept["soon"]
    if behind:
        lines.append(
            f"  {behind:,} of the {soon:,} contracts that expire by "
            f"{_day(through + _WEEK)} are not held up to now"
        )
    if kept["since"]:
        since = date.fromisoformat(kept["since"])
        lines.append(
            f"  the job began on {since:%A} {since.day}: what expired before is not counted"
        )
    return "\n".join(lines)


def _state(week: Week) -> str:
    if week.is_complete:
        return "COMPLETE."
    if week.is_finished:
        return "Finished, but not whole: Dhan no longer serves the rest."
    if week.is_over:
        return "Not complete, and its weekend is over."
    return f"Not complete yet; there is time until {_day(week.monday + timedelta(days=6))}."


def _day(day: date) -> str:
    return f"{day.day} {day:%B}"


def together(weeks: Sequence[Week]) -> str:
    return "\n".join(text_of(as_json(week)) for week in weeks)
