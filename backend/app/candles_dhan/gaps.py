"""The days a live future still lacks, asked again every night until Dhan gives them.

FYERS gives a future its own candles only once it has expired, so its files lack the days up
to the last expiry before it was asked. Dhan has them while the contract lives, and drops the
contract when it expires. So they are asked for now, kept, and added to the files later
(``added``). An answer that brings no day Dhan had not given before is not kept.

One question covers 88 days. That is more than a future of NSE or BSE lives, but MCX lists
some of its own a year ahead: those are asked further and further back, until a window is
empty.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import date, timedelta

from app.candles_dhan.asker import Job
from app.candles_dhan.catalogue import key_of
from app.candles_dhan.client import Ask
from app.candles_dhan.instruments import MCX_SEGMENT, Instrument
from app.candles_dhan.ist import DAY
from app.candles_dhan.order import WINDOW_DAYS, Phase, Work, windows
from app.candles_dhan.store import Store

# Days that lie further apart than this many stretches are asked for in one question.
MOST_SPANS = 3
# Windows before the first, one after another: five years, which is as far as Dhan goes.
MOST_WINDOWS_BACK = 21

Lacking = dict[Instrument, list[date]]
Saved = Callable[[Instrument, date], bool]


def live_futures(store: Store, session: date, mcx_day: date) -> list[tuple[Instrument, date]]:
    """Every future that lives on the last day that is over, and that day."""
    return [
        (item, through)
        for item, through in (
            *((i, session) for i in store.instruments(session) if i.segment != MCX_SEGMENT),
            *((i, mcx_day) for i in store.instruments(mcx_day, MCX_SEGMENT)),
        )
        if item.is_future
    ]


def lacking(
    store: Store, futures: Iterable[tuple[Instrument, date]], is_saved: Saved = lambda *_: False
) -> Lacking:
    """The market days on which each future was listed, before the last one, for which Dhan
    has given no candle and which no file has.

    The last day is left out: it was asked for this very evening. So is a future that has
    not answered at all yet, since its own question asks for everything.
    """
    markets: dict[str, list[date]] = {}
    begins: dict[tuple[str, date], date] = {}
    held = store.held_all()
    found: Lacking = {}
    for item, through in futures:
        segment, key = item.segment, key_of(item)
        if key not in held or held[key].to is None:
            continue
        if segment not in markets:
            markets[segment] = store.market_days(segment)
            begins |= {(segment, expiry): d for expiry, d in store.first_days(segment).items()}
        given = store.given(key)
        # MCX lists each commodity's months at a time of its own; the others all together.
        first = begins.get((segment, item.expiry))
        if segment == MCX_SEGMENT:
            first = min(given, default=None)
        if first is None:
            continue
        # One that joined the lists later has no days before that.
        first = max(first, store.first_listed(item) or first)
        days = [day for day in markets[segment] if first <= day < through and day not in given]
        if left := [day for day in days if not is_saved(item, day)]:
            found[item] = left
    return found


def jobs_for(store: Store, days: Lacking) -> list[Job]:
    """The questions that ask for these days, and as little else as three of them allow."""
    markets = {segment: store.market_days(segment) for segment in {i.segment for i in days}}
    return [
        Job(item, tuple(Ask.candles(item, *span) for span in _spans(some, markets[item.segment])))
        for item, some in days.items()
    ]


def stretches(days: Sequence[date], market: Iterable[date]) -> list[tuple[date, date]]:
    """``days`` as runs of market days that follow one another."""
    order = {day: place for place, day in enumerate(market)}
    runs = [(days[0], days[0])]
    for day in days[1:]:
        first, last = runs[-1]
        if order[day] == order[last] + 1:
            runs[-1] = first, day
        else:
            runs.append((day, day))
    return runs


def _spans(days: Sequence[date], market: Iterable[date]) -> list[tuple[date, date]]:
    runs = stretches(days, market)
    if len(runs) > MOST_SPANS:
        runs = [(days[0], days[-1])]
    return [span for run in runs for span in windows(*run)]


def jobs_back(store: Store, futures: Iterable[Instrument]) -> list[Job]:
    """One window further back for each future of MCX that may have been listed by then."""
    found = []
    for item in futures:
        reached = store.reached(key_of(item)) if item.segment == MCX_SEGMENT else None
        if reached is None or reached[1] or not store.given(key_of(item)):
            continue
        last = reached[0] - DAY
        first = last - timedelta(days=WINDOW_DAYS - 1)
        found.append(Job(item, (Ask.candles(item, first, last),)))
    return found


def work_of(futures: Iterable[tuple[Instrument, date]], session: date) -> Work:
    return Work(Phase.GAPS, "futures", tuple(item for item, _ in futures), session)


def ask_gaps(run, session: date, mcx_day: date, is_saved: Saved) -> Lacking:
    """Ask for all of them once, and say which days are still lacking after that."""
    store: Store = run.store
    store.learn_given()
    futures = live_futures(store, session, mcx_day)
    wanted = run.narrowed(work_of(futures, session))
    if wanted is None:
        return {}
    asked = set(wanted.items)
    futures = [(item, through) for item, through in futures if item in asked]
    counts = run.report.phases.setdefault(Phase.GAPS, Counter())
    behind = [item for item, _ in futures]
    for _ in range(MOST_WINDOWS_BACK):
        jobs = jobs_back(store, behind)
        if not jobs:
            break
        run.progress.begin(Phase.GAPS, "MCX futures, further back", len(jobs))
        # One that failed waits for the next evening, as every other question here does.
        behind = _ask(run, jobs, counts, back=True)
    days = lacking(store, futures, is_saved)
    run.progress.begin(Phase.GAPS, "live futures", len(days))
    _ask(run, jobs_for(store, days), counts)
    run.progress.end()
    left = {item: sorted(set(some) - store.given(key_of(item))) for item, some in days.items()}
    return {item: some for item, some in left.items() if some}


def _ask(run, jobs: list[Job], counts: Counter, *, back: bool = False) -> list[Instrument]:
    """A question that fails is not asked again tonight, and holds nothing up. Returns whose
    were answered."""
    answered = []
    for outcome in run.outcomes(jobs):
        news = [one for one in outcome.answers if run.store.is_news(one.ask, one.reply)]
        run.keep_each(outcome.job, news)
        if outcome.trouble is None and len(outcome.answers) == len(outcome.job.asks):
            counts["asked"] += 1
            counts["with candles"] += bool(news)
            run.progress.count(Phase.GAPS, has_candles=bool(news))
            if back:
                [one] = outcome.answers
                key = key_of(outcome.job.item)
                run.store.note_reached(key, one.ask.first, is_whole=not news)
            answered.append(outcome.job.item)
    return answered
