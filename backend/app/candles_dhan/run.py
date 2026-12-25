"""One run of the job: ask what is due, in order, then have the day files written.

A run can end anywhere and the next one goes on: what is held is in the store, and the
plan is made afresh from it each time.
"""

from __future__ import annotations

import logging
import shutil
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np

from app.candles_dhan.answers import AnswerError
from app.candles_dhan.asker import (
    BLOCKED_SECONDS,
    WORKERS,
    Answered,
    Asker,
    Halt,
    Job,
    Outcome,
    halt_for,
)
from app.candles_dhan.beyond import Beyond
from app.candles_dhan.blockwatch import BlockWatch
from app.candles_dhan.client import INTRADAY
from app.candles_dhan.due import done_already, due_works, lost_contracts
from app.candles_dhan.fallback import ask_unserved
from app.candles_dhan.gaps import ask_gaps, live_futures
from app.candles_dhan.instruments import (
    CASH_SEGMENT,
    INDEX,
    INDEX_SEGMENT,
    Instrument,
    ListError,
)
from app.candles_dhan.ist import at, ist_time
from app.candles_dhan.names import index_names, spot_index
from app.candles_dhan.order import Phase, Work, is_nightly
from app.candles_dhan.pace import PER_SECOND, Pace
from app.candles_dhan.progress import Progress, State
from app.candles_dhan.sessions import OPENS, ClosedHours, Sessions
from app.candles_dhan.store import RECENTLY_DAYS, Store

logger = logging.getLogger(__name__)

# Strikes asked first, to learn whether Dhan still serves an expiry on its last evening.
PROBES = 6
LIST_WAIT_SECONDS = 10 * 60.0
FIRST_WAIT_SECONDS = 10 * 60.0
MOST_FIRST_WAITS = 6
LEAST_FREE_BYTES = 20 * 2**30
FULL_SECONDS = 60 * 60.0
LOSSES_SHOWN_DAYS = 14
# Writing takes less than this, an evening's adding to FYERS' files included.
WRITING_SECONDS = 60 * 60.0
_FIRST = ("NSE", "NIFTY")
_FIRST_MINUTE, _SECOND_MINUTE = (9, 15), (9, 16)
# The day files are written after these, and once more at the end.
_BEFORE_THE_FALLBACK = frozenset({Phase.SPOTS, Phase.EXPIRING, Phase.MCX_EARLY, Phase.LATE})
_BUILD_AFTER = frozenset({Phase.CASH, Phase.LATER})
# What no day file of the evening waits for: the futures' missing days come before it.
_AFTER_THE_GAPS = frozenset({Phase.MCX, Phase.REST})


@dataclass
class Report:
    """What one run did, in the words the operator reads."""

    session: date | None = None
    mcx_day: date | None = None
    began: float = 0.0
    ended: float = 0.0
    asked: int = 0
    phases: dict[Phase, Counter] = field(default_factory=dict)
    unserved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    # Contracts that expired and gave no candle for their last day.
    silent: list[str] = field(default_factory=list)
    # Files that were written without an instrument, and what is gone for good.
    lacking: list[str] = field(default_factory=list)
    lost: list[str] = field(default_factory=list)
    odd: Counter = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)
    stopped: str | None = None
    resume_at: float | None = None


class Run:
    def __init__(
        self,
        store: Store,
        client,
        keeper,
        sessions: Sessions,
        *,
        fetch_list: Callable[[], bytes],
        files,
        pace: Pace,
        watch: BlockWatch | None = None,
        beyond: Beyond | None = None,
        only: Callable[[Work], Work | None] | None = None,
        progress: Progress | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] | None = None,
        say: Callable[[str], None] = logger.info,
        workers: int = WORKERS,
    ) -> None:
        """``files`` writes the day files: ``build`` during a run, ``settle`` at its end.
        Its ``rows`` finds an instrument's candles wherever they are by then.
        ``only`` narrows the plan (the trial)."""
        self.store = store
        self.keeper = keeper
        self.sessions = sessions
        self.report = Report()
        self._fetch_list = fetch_list
        self._files = files
        self._only = only or (lambda work: work)
        self._clock = clock
        self._say = say
        self._pace = pace
        self.progress = progress or Progress()
        self.progress.requests, self.progress.troubles = self._requests, self._troubles
        self._beyond = beyond or Beyond(None, clock)
        self._asker = Asker(
            client,
            keeper,
            pace,
            sessions,
            watch=watch,
            beyond=self._beyond,
            clock=clock,
            sleep=sleep,
            workers=workers,
        )
        # The day's number of requests, if the last run stopped for that alone.
        self.full_at: int | None = None
        self._failed: list[Job] = []
        self._first_waits: Counter[date] = Counter()
        self._early_done: date | None = None
        # The session whose evening has asked for the days that futures lack.
        self._gaps_done: date | None = None
        self._spots: dict[date, dict[tuple[str, str], Instrument]] = {}
        self._stamps_shifted = False
        self._free_bytes: Callable[[], int] = lambda: shutil.disk_usage(store.root).free

    def stop(self) -> None:
        self._asker.stop()

    @property
    def most_a_day(self) -> int:
        return self._pace.per_day

    @property
    def deadline(self) -> float | None:
        return self._asker.deadline

    @deadline.setter
    def deadline(self, moment: float | None) -> None:
        self._asker.deadline = moment

    def once(self) -> Report:
        """Ask everything that is due now. Never raises for what Dhan or the network does."""
        now, leaves_files = self._now(), False
        self.report = Report(began=now.timestamp())
        self._failed, self._spots, self.full_at = [], {}, None
        self._asker.begin()
        session = self.sessions.last_closed(now)
        mcx_day = self.sessions.last_mcx_closed(now)
        self.report.session, self.report.mcx_day = session, mcx_day
        # What is lost is counted at the end; until then the last count stands.
        self._show_losses(session)
        self.progress.evening(session, mcx_day)
        self.progress.state(State.ASKING)
        try:
            self._check_disk()
            self._learn_list(now)
            self._check_account()
            whole = self._ask_first(session)
            fallen_back = False
            works = self._works(now)
            self.progress.plan(works, self._done_already(now))
            for work in works:
                self._end_if_a_day_closed(session, mcx_day)
                if not fallen_back and work.phase not in _BEFORE_THE_FALLBACK:
                    ask_unserved(self)
                    fallen_back = True
                if work.phase in _AFTER_THE_GAPS:
                    self._fill_gaps(session, mcx_day)
                self.progress.begin(work.phase, work.title, len(work.items))
                self._do(work if whole or work.through != session else _partly(work))
                self.progress.end()
                if work.phase in _BUILD_AFTER:
                    self._write_days(session, mcx_day)
            if not fallen_back:
                ask_unserved(self)
            self._try_failed_again()
            self._fill_gaps(session, mcx_day)
        except Halt as halt:
            self.report.stopped, self.report.resume_at = halt.reason, halt.resume_at
            leaves_files, self.full_at = halt.leaves_files, halt.full_at
        self._name_failed(session)
        if not self._asker.stopping and not leaves_files:
            self._write_days(session, mcx_day, settle=True)
        self._name_losses(session, mcx_day)
        self.report.ended = self._clock()
        return self.report

    def ask(self, phase: Phase, jobs: Iterable[Job]) -> list[Instrument]:
        """Ask, keep every answer, and return the instruments that were answered. Their candles
        are in the store: a work's together, 90 days of 2,900 shares, would fill the memory."""
        counts = self.report.phases.setdefault(phase, Counter())
        found: list[Instrument] = []
        for outcome in self._asker.outcomes(jobs, can_wait=phase is Phase.REST):
            rows = self._keep(outcome)
            self.progress.still_here()
            if outcome.answers and rows is not None:
                self.progress.count(phase, has_candles=bool(len(rows)))
                found.append(outcome.job.item)
                counts["asked"] += 1
                counts["with candles"] += bool(len(rows))
        return found

    def outcomes(self, jobs: Iterable[Job]) -> Iterator[Outcome]:
        """Every job's outcome, its requests counted. Nothing of it is kept yet."""
        for outcome in self._asker.outcomes(jobs):
            self._count_sent(outcome)
            yield outcome

    def narrowed(self, work: Work) -> Work | None:
        """What a small trial leaves of a work."""
        return self._only(work)

    def note(self, text: str) -> None:
        if text not in self.report.notes:
            self.report.notes.append(text)
            self._say(text)

    # --- the plan -----------------------------------------------------------------------

    def _works(self, now: datetime) -> list[Work]:
        works = due_works(self.store, self.sessions, now, early_done=self._early_done)
        return [narrowed for work in works if (narrowed := self._only(work)) is not None]

    def _done_already(self, now: datetime) -> dict[Phase, tuple[int, int]]:
        """For the dashboard alone, so whatever goes wrong here costs no night."""
        try:
            return done_already(self.store, self.sessions, now, self._only)
        except Exception:  # noqa: BLE001 - the picture then goes on from what it knows
            logger.exception("what is done already could not be counted")
            return {}

    def _learn_list(self, now: datetime) -> None:
        """Fetch the day's list, and once more after four: contracts are added each day."""
        newest, opened = self.store.newest_list(), at(now.date(), OPENS)
        is_todays = newest == now.date()
        if is_todays and (now.timestamp() < opened or self.store.list_time() >= opened):
            return
        try:
            data = self._fetch_list()
            listing = self.store.save_list(now.date(), data, fetched_at=now.timestamp())
        except ClosedHours as exc:
            raise halt_for(exc.pause, exc.until.timestamp()) from exc
        except (ListError, OSError) as exc:
            if newest is None:
                raise Halt(
                    f"Dhan's instrument list could not be read ({exc})",
                    self._clock() + LIST_WAIT_SECONDS,
                ) from exc
            self.note(f"today's instrument list could not be read ({exc}); using {newest}'s")
            return
        unnamed = [
            f"{i.exchange} {i.name}"
            for i in listing.instruments
            if i.kind == INDEX and (i.exchange, i.name) not in index_names()
        ]
        if unnamed:
            self._say(f"indices without a spelling, not asked for: {', '.join(unnamed)}")
        if listing.refused:
            example = listing.refused[0]
            self.note(f"{len(listing.refused)} rows of the list were refused, such as {example}")

    def _check_account(self) -> None:
        """Before a night is spent: is the token accepted, and the data plan active?"""
        account = self._asker.account()
        if account is None or not (account.is_active or account.is_refused):
            word = f" ({account.data_plan})" if account and account.data_plan else ""
            self.note(f"Dhan's profile does not say that the data plan is active{word}; going on")
        elif account.is_refused:
            until = f", valid until {account.data_until}" if account.data_until else ""
            raise Halt(
                f"Dhan says the account's data plan is {account.data_plan!r}{until}: "
                "it has to be renewed with Dhan",
                self._clock() + BLOCKED_SECONDS,
            )

    def _ask_first(self, session: date) -> bool:
        """NIFTY, before all else: does Dhan have the day yet? False: not, after an hour."""
        nifty = self._spots_of(session).get(_FIRST)
        if nifty is None:
            raise Halt("NIFTY is not in Dhan's instrument list", self._clock() + LIST_WAIT_SECONDS)
        if self.store.held(nifty).last_day != session:
            self.ask(Phase.SPOTS, [self._job(nifty, session, whole=True)])
        rows = self._files.rows(nifty, session)
        if not len(rows):
            if self._first_waits[session] < MOST_FIRST_WAITS:
                self._first_waits[session] += 1
                raise Halt(
                    f"Dhan has no candle of NIFTY for {session} yet",
                    self._clock() + FIRST_WAIT_SECONDS,
                )
            self.note(
                f"Dhan has had no candle of NIFTY for {session} for an hour. The rest is asked, "
                "and asked again next time. If that day was a holiday, add it to MARKET_HOLIDAYS"
            )
            return False
        clocks = {(t.hour, t.minute) for t in map(ist_time, rows["stamp"][:2].tolist())}
        self._stamps_shifted = _SECOND_MINUTE in clocks and _FIRST_MINUTE not in clocks
        if self._stamps_shifted:
            self.note(
                "NIFTY's first candle is stamped 09:16, not 09:15: Dhan stamps a candle's end. "
                "No day file is written; the raw answers are kept"
            )
        return True

    def _end_if_a_day_closed(self, session: date, mcx_day: date) -> None:
        """A run of many hours: what has just closed comes before the rest of its plan."""
        now = self._now()
        if (self.sessions.last_closed(now), self.sessions.last_mcx_closed(now)) != (
            session,
            mcx_day,
        ):
            raise Halt("a day has closed", now.timestamp())
        self._check_disk()

    def _check_disk(self) -> None:
        """The disk is shared with the archive of the live capture, which comes first."""
        free = self._free_bytes()
        if free < LEAST_FREE_BYTES:
            raise Halt(f"only {free // 2**30} GB free on the disk", self._clock() + FULL_SECONDS)

    # --- one phase ------------------------------------------------------------------------

    def _do(self, work: Work) -> None:
        if work.phase in (Phase.EXPIRING, Phase.LATE) and work.items[0].is_option:
            self._ask_while_served(work)
            return
        self._ask_work(work, work.items)
        if work.phase is Phase.MCX_EARLY:
            self._early_done = work.through

    def _ask_work(self, work: Work, items: Sequence[Instrument]) -> list[Instrument]:
        found = self.ask(work.phase, self._jobs(items, work))
        if work.whole:
            self._name_silent(item for item in found if item.expiry == work.through)
        return found

    def _ask_while_served(self, work: Work) -> None:
        """The strikes around the money first: does Dhan still serve this expiry?"""
        option, day = work.items[0], work.through
        if self.store.traded_on(option, day):  # an earlier run has its answer already
            self._ask_the_rest(work, work.items)
            return
        spot = self._spot_close(option, day)
        ordered = _from_the_money(work.items, spot)
        probes, rest = ordered[:PROBES], ordered[PROBES:]
        found = self._ask_work(work, probes)
        if not self.store.traded_on(option, day) and self._is_dropped(option, spot, found, day):
            self._fall_back_on(work)
            return
        self._ask_the_rest(work, rest)

    def _ask_the_rest(self, work: Work, items: Sequence[Instrument]) -> None:
        """Dhan may drop the expiry while it is being asked: then, too, the fallback."""
        found = self._ask_work(work, items)
        recent = work.through - timedelta(days=RECENTLY_DAYS)
        lately = {}
        for item in found:
            held = self.store.held(item)
            if held.last_day is None or held.last_day >= recent:
                lately[item] = held.to is None or held.to < work.through
        silent = sum(lately.values())
        if silent and silent >= min(PROBES, len(lately)):
            self._fall_back_on(work)

    def _fall_back_on(self, work: Work) -> None:
        self.report.unserved.append(work.title)
        self.store.note_unserved(work.items[0])
        self.note(f"Dhan does not serve {work.title} on its last evening")

    def _is_dropped(
        self, option: Instrument, spot: int | None, found: Iterable[Instrument], day: date
    ) -> bool:
        """Whether the probes' silence means that Dhan no longer serves the expiry.

        It does if one of them traded in the days before. Without that, only the money of an
        underlying that trades all day is sure to have candles.
        """
        held = [(item, self.store.held(item).last_day) for item in found]
        recent = day - timedelta(days=RECENTLY_DAYS)
        traded = [item for item, last in held if last is not None and last >= recent]
        is_liquid = spot is not None and is_nightly(option)
        if traded:
            return is_liquid or all(self.store.was_refused(item) for item in traded)
        return is_liquid and bool(held) and all(last is None for _, last in held)

    def _name_silent(self, items: Iterable[Instrument]) -> None:
        """Contracts whose last day is still not known: they are asked for once more."""
        for item in items:
            to = self.store.held(item).to
            if to is None or to < item.expiry:
                self.store.note_failure(item, self.report.session)
                what = "future" if item.is_future else f"{item.strike_paise / 100:g}{item.side}"
                self.report.silent.append(f"{item.exchange} {item.name} {item.expiry} {what}")

    def _spot_close(self, item: Instrument, day: date) -> int | None:
        """The underlying's last price on ``day``, in paise."""
        spots = self._spots_of(day)
        name = spot_index(item.exchange, item.name)
        # A stock's options on BSE have the same stock's price on NSE for their middle.
        spot = spots.get((item.exchange, name)) or spots.get((CASH_SEGMENT, item.name))
        rows = self._files.rows(spot, day) if spot is not None else ()
        return int(rows["close"][-1]) if len(rows) else None

    def _spots_of(self, day: date) -> dict[tuple[str, str], Instrument]:
        """Indices by exchange and name, stocks by segment and name."""
        if day not in self._spots:
            self._spots = {
                day: {
                    (i.exchange if i.segment == INDEX_SEGMENT else i.segment, i.name): i
                    for i in self.store.instruments(day)
                    if i.expiry is None
                }
            }
        return self._spots[day]

    def _jobs(self, items: Iterable[Instrument], work: Work) -> Iterable[Job]:
        return (self._job(item, work.through, whole=work.whole) for item in items)

    def _job(self, item: Instrument, through: date, *, whole: bool) -> Job:
        listed = self.store.first_listed(item)
        return Job.of(item, self.store.held(item), through, listed, whole=whole)

    def _count_sent(self, outcome: Outcome) -> None:
        for day, sent in outcome.sent.items():
            self.store.count_requests(day, sent)
            self.report.asked += sent

    def _keep(self, outcome: Outcome) -> np.ndarray | None:
        self._count_sent(outcome)
        rows, trouble = self.keep_each(outcome.job, outcome.answers)
        if trouble is not None or outcome.trouble is not None:
            self._failed.append(outcome.job)
            return None
        return rows

    def keep_each(
        self, job: Job, answers: Iterable[Answered]
    ) -> tuple[np.ndarray | None, str | None]:
        """Keep the answers. Their candles, and what was wrong if one could not be read."""
        rows, trouble = None, None
        for answered in answers:
            try:
                found = self.store.keep(
                    answered.ask,
                    answered.reply,
                    session=self.report.session,
                    asked_at=answered.at,
                    whole=job.whole,
                )
            except AnswerError as exc:
                trouble = str(exc)
                continue
            self.report.odd.update(found.odd)
            rows = found.rows if rows is None else np.concatenate([rows, found.rows])
        return rows, trouble

    def _fill_gaps(self, session: date, mcx_day: date) -> None:
        """Once an evening: the days that live futures lack are asked for, and from the first
        day on added to the files. A fault is said and stops nothing else."""
        if self._gaps_done == session:
            return
        try:
            lacking = ask_gaps(self, session, mcx_day, self._files.is_saved)
            self._gaps_done = session
            if self._stamps_shifted:
                return
            live = [item for item, _ in live_futures(self.store, session, mcx_day)]
            self._say_writing()
            notes = self._files.add_missing(session, live, lacking, until=self.deadline)
        except Halt:
            raise
        except Exception as exc:  # noqa: BLE001 - as for the day files
            logger.exception("the futures' missing days could not be added")
            notes = [f"the futures' missing days could not be added ({type(exc).__name__}: {exc})"]
            self._gaps_done = session
        for text in notes:
            self.note(text)
        self.progress.state(State.ASKING)

    # --- the end ----------------------------------------------------------------------------

    def _try_failed_again(self) -> None:
        failed, self._failed = self._failed, []
        if failed:
            self.ask(Phase.REST, [self._again(job) for job in failed])

    def _again(self, job: Job) -> Job:
        """The same question; for candles, from where they are held by now."""
        if job.asks[0].path != INTRADAY:
            return job
        return self._job(job.item, job.asks[-1].last, whole=job.whole)

    def _name_failed(self, session: date) -> None:
        for job in self._failed:
            item = job.item
            if job.asks[0].path == INTRADAY:
                self.store.note_failure(item, session)
            self.report.failed.append(f"{item.segment} {item.security_id} {item.name}")

    def _name_losses(self, session: date, mcx_day: date) -> None:
        """What can never be had again, and the files that had to be written without someone."""
        lost: Counter[tuple[str, str, date]] = Counter(
            (item.exchange, item.name, item.expiry)
            for item in lost_contracts(self.store, session, mcx_day)
            if self._files.since is None or item.expiry >= self._files.since
        )
        for (exchange, name, expiry), count in lost.items():
            what = f"{exchange} {name} {expiry}"
            self.store.note_lost(what, expiry, f"no last day for {count} contracts")
        self._show_losses(session)

    def _show_losses(self, session: date) -> None:
        self.report.lost = self.store.lost(session - timedelta(days=LOSSES_SHOWN_DAYS))
        self.report.lacking = self.store.lacking()

    def _write_days(self, session: date, mcx_day: date, *, settle: bool = False) -> None:
        """A fault here is said and never stops the asking: what expires cannot wait."""
        if self._stamps_shifted or self.store.newest_list() is None:
            return
        self._say_writing()
        try:
            self._files.build(session, mcx_day)
            for text in self._files.settle(session, mcx_day) if settle else ():
                self.note(text)
        except Exception as exc:  # noqa: BLE001 - a full disk, a refused folder, a fault of ours
            logger.exception("the day files could not be written")
            self.note(f"the day files could not be written ({type(exc).__name__}: {exc})")
        self.progress.state(State.ASKING)

    def _say_writing(self) -> None:
        self.progress.state(State.WRITING, until=self._clock() + WRITING_SECONDS)

    def _requests(self) -> dict[str, float]:
        today = self._now().date()
        return {
            "today": self.store.requests(today),
            "most": self._pace.per_day,
            "per_second": round(self._pace.per_second, 2),
            "fastest": PER_SECOND,
            "refusals": self._pace.refusals,
        }

    def _troubles(self) -> dict[str, list[str]]:
        found = self.report
        return {
            "lost": found.lost,
            "unserved": found.unserved,
            "silent": found.silent,
            "failed": found.failed,
            "lacking": found.lacking,
            "notes": [*found.notes, *([said.words] if (said := self._beyond.said) else [])],
        }

    def _now(self) -> datetime:
        return ist_time(self._clock())


def _partly(work: Work) -> Work:
    return Work(work.phase, work.title, work.items, work.through, whole=False)


def _from_the_money(items: Iterable[Instrument], spot: int | None) -> list[Instrument]:
    ordered = sorted(items, key=lambda i: (i.strike_paise, i.side))
    centre = spot if spot is not None else ordered[len(ordered) // 2].strike_paise
    return sorted(ordered, key=lambda i: abs(i.strike_paise - centre))
