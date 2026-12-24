"""Asking Dhan from a few threads at once: pace, token, tries, and when to stop.

A halt is for the whole run and says when going on can help. One worker's halt ends the
others' work at their next question.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import date, timedelta

from app.candles_dhan.client import (
    Account,
    Ask,
    Blocked,
    BlockWarning,
    RateLimited,
    Reply,
    ServerTrouble,
    TokenRefused,
)
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.ist import DAY, at, day_start, ist_day, ist_time
from app.candles_dhan.order import first_day, windows
from app.candles_dhan.pace import EVENING_SHARE, MUCH_SLOWER, DayIsFull, EveningsShare, Pace
from app.candles_dhan.sessions import OPENS, ClosedHours, Sessions
from app.candles_dhan.store import Held
from app.candles_dhan.token import NoToken

logger = logging.getLogger(__name__)

WORKERS = 4
# Waits between the tries of one question that met a server error.
RETRY_SECONDS = (2.0, 8.0, 30.0)
# So many jobs in a row that found the servers down mean they are down.
DOWN_AFTER_JOBS = 10
DOWN_SECONDS = 15 * 60.0
MOST_PACE_REFUSALS = 5
MOST_TOKEN_WAITS = 6
MOST_TOKENS_REFUSED = 2
BLOCKED_SECONDS = 60 * 60.0
# After Dhan warned of a block. A second warning the same day ends the day.
WARNED_SECONDS = 60 * 60.0


class Halt(Exception):
    """The run stops. ``resume_at`` is when it can go on, or ``None`` if that is not known."""

    def __init__(self, reason: str, resume_at: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.resume_at = resume_at


@dataclass(frozen=True)
class Job:
    """One instrument, and the questions that bring it up to date, oldest days first."""

    item: Instrument
    asks: tuple[Ask, ...]
    whole: bool = True

    @classmethod
    def of(
        cls, item: Instrument, held: Held, through: date, listed: date | None, *, whole: bool
    ) -> Job:
        spans = windows(first_day(held, through, listed), through)
        return cls(item, tuple(Ask.candles(item, *span) for span in spans), whole)


@dataclass(frozen=True)
class Answered:
    ask: Ask
    reply: Reply
    at: int


@dataclass(frozen=True)
class Outcome:
    job: Job
    answers: tuple[Answered, ...]
    # Requests sent, by day: a question may be sent more than once.
    sent: dict[date, int]
    # What Dhan's servers said when the job could not be finished.
    trouble: str | None = None


class Asker:
    def __init__(
        self,
        client,
        keeper,
        pace: Pace,
        sessions: Sessions,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], object] | None = None,
        workers: int = WORKERS,
    ) -> None:
        self._client = client
        self._keeper = keeper
        self._pace = pace
        self._sessions = sessions
        self._clock = clock
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._workers = workers
        self._halt: Halt | None = None
        self._token_lock, self._warning_lock = threading.Lock(), threading.Lock()
        self._last_refused: str | None = None
        self._refused_in_a_row = 0
        self._down_in_a_row = 0
        self._can_wait = False
        self._warning: Halt | None = None
        self._warned_on: date | None = None
        # When the run has to end for something else, in epoch seconds.
        self.deadline: float | None = None

    def stop(self) -> None:
        self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def begin(self) -> None:
        """Forget what stopped the last run."""
        self._halt = None
        self._refused_in_a_row = self._down_in_a_row = 0

    def outcomes(self, jobs: Iterable[Job], *, can_wait: bool = False) -> Iterator[Outcome]:
        """Every job's outcome as it comes, then the halt if there was one.

        ``can_wait``: before a trading day's evening these leave it its share of requests.
        """
        self._can_wait = can_wait
        waiting = iter(jobs)
        pending: set[Future[Outcome]] = set()
        with ThreadPoolExecutor(self._workers) as pool:
            while True:
                while self._halt is None and len(pending) < self._workers:
                    job = next(waiting, None)
                    if job is None:
                        break
                    pending.add(pool.submit(self._work, job))
                if not pending:
                    break
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    yield future.result()
        if self._halt is not None:
            raise self._halt

    def account(self) -> Account | None:
        """What Dhan says of the account, or ``None`` when it does not say."""
        while True:
            token = self._token()
            try:
                found = self._send(self._client.profile, token)
            except TokenRefused as exc:
                self._refused(token, exc)
            except (RateLimited, ServerTrouble) as exc:
                logger.warning("Dhan's profile call: %s", exc)
                return None
            else:
                self._refused_in_a_row = 0
                return found

    def _work(self, job: Job) -> Outcome:
        answers: list[Answered] = []
        sent: dict[date, int] = {}
        try:
            for ask in job.asks:
                answers.append(self._answer(ask, sent))
        except Halt as halt:
            self._halt = self._halt or halt
        except ServerTrouble as trouble:
            self._note_down(str(trouble))
            return Outcome(job, tuple(answers), sent, str(trouble))
        return Outcome(job, tuple(answers), sent)

    def _answer(self, ask: Ask, sent: dict[date, int]) -> Answered:
        tries = 0
        while True:
            token = self._token()
            self._turn()
            today = ist_day(self._clock())
            sent[today] = sent.get(today, 0) + 1
            try:
                reply = self._send(self._client.ask, ask, token)
            except RateLimited as exc:
                self._too_fast(exc)
            except TokenRefused as exc:
                self._refused(token, exc)
            except ServerTrouble:
                if tries == len(RETRY_SECONDS):
                    raise
                self._sleep(RETRY_SECONDS[tries])
                tries += 1
            else:
                self._refused_in_a_row = self._down_in_a_row = 0
                return Answered(ask, reply, int(self._clock()))

    def _send(self, call: Callable, *given: object):
        """One request. What ends the run for whoever sent it becomes a halt here."""
        try:
            return call(*given)
        except ClosedHours as exc:
            raise Halt("the market's hours begin", exc.until.timestamp()) from exc
        except BlockWarning as exc:
            raise self._warned(exc) from exc
        except Blocked as exc:
            raise Halt(
                f"Dhan does not let this account use its data ({exc}): is the data plan active?",
                self._clock() + BLOCKED_SECONDS,
            ) from exc

    def _turn(self) -> None:
        self._check()
        today, evening = ist_day(self._clock()), None
        if self._can_wait and self._sessions.is_trading_day(today):
            evening = at(today, OPENS)
        try:
            is_before = evening is not None and self._clock() < evening
            self._pace.take(leave=EVENING_SHARE if is_before else 0)
        except DayIsFull as exc:
            raise Halt(str(exc), day_start(today + DAY)) from exc
        except EveningsShare as exc:
            raise Halt(str(exc), evening) from exc
        self._check()

    def _check(self) -> None:
        if self._stop.is_set():
            raise Halt("asked to stop")
        if self._halt is not None:
            raise self._halt
        now = ist_time(self._clock())
        if self._sessions.is_quiet(now):
            until = self._sessions.may_ask_from(now)
            raise Halt("the market's hours begin", until.timestamp())
        if self._warning is not None and self._clock() < self._warning.resume_at:
            raise self._warning
        if self.deadline is not None and self._clock() >= self.deadline:
            raise Halt("the morning's token is due", self.deadline)

    def _token(self) -> str:
        with self._token_lock:
            for _ in range(MOST_TOKEN_WAITS):
                self._check()
                try:
                    return self._keeper.token()
                except NoToken as exc:
                    if exc.retry_at is None:
                        raise Halt(str(exc)) from exc
                    logger.warning("%s; asking again later", exc)
                    self._sleep(max(exc.retry_at - self._clock(), 1.0))
            raise Halt("no Dhan token after several tries", self._clock() + DOWN_SECONDS)

    def _refused(self, token: str, exc: TokenRefused) -> None:
        with self._token_lock:
            if token == self._last_refused:
                return  # another worker's question with the same token
            self._last_refused = token
            self._keeper.refused(token)
            self._refused_in_a_row += 1
            if self._refused_in_a_row >= MOST_TOKENS_REFUSED:
                raise Halt(
                    f"Dhan refused a fresh token as well ({exc})", self._clock() + DOWN_SECONDS
                ) from exc

    def _too_fast(self, exc: RateLimited) -> None:
        times = self._pace.slow_down()
        logger.warning("Dhan: too many requests (%s), refusal %d; slowing down", exc, times)
        if times >= MOST_PACE_REFUSALS:
            now = ist_time(self._clock())
            hour = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1, minutes=1)
            raise Halt(f"too many requests for Dhan, {times} times", hour.timestamp()) from exc

    def _warned(self, exc: BlockWarning) -> Halt:
        """Nothing more is sent for an hour, and after a second warning not this day."""
        with self._warning_lock:
            now = self._clock()
            if self._warning is not None and now < self._warning.resume_at:
                return self._warning  # another worker's question of the same moment
            today = ist_day(now)
            is_second = self._warned_on == today
            self._warned_on = today
            self._pace.slow_down(MUCH_SLOWER)
            self._warning = Halt(
                f"Dhan warns that it may block the account ({exc})"
                + (", for the second time today" if is_second else ""),
                day_start(today + DAY) if is_second else now + WARNED_SECONDS,
            )
            return self._warning

    def _note_down(self, trouble: str) -> None:
        self._down_in_a_row += 1
        if self._down_in_a_row >= DOWN_AFTER_JOBS:
            self._halt = self._halt or Halt(
                f"Dhan's servers do not answer ({trouble})", self._clock() + DOWN_SECONDS
            )
