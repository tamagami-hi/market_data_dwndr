"""The dry run: a session's questions counted and timed. No token, nothing asked."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from app.candles_dhan.catalogue import Key, key_of
from app.candles_dhan.due import due_works
from app.candles_dhan.gaps import jobs_back, jobs_for, lacking, live_futures
from app.candles_dhan.ist import DAY, IST
from app.candles_dhan.order import Phase, Work, first_day, windows
from app.candles_dhan.pace import EVENING_SHARE, MORNING_SHARE, PER_DAY, PER_SECOND
from app.candles_dhan.sessions import MCX_OVER, OPENS, TOKEN_AT, Sessions
from app.candles_dhan.store import NOTHING, Held, Store

_EXAMPLES = 3


@dataclass
class _Clock:
    """Sends requests at the job's pace, within each day's share."""

    now: datetime
    sessions: Sessions
    per_day: int
    asked: int = 0

    def send(self, requests: int, until: datetime, *, can_wait: bool = False) -> int:
        """Send up to ``requests`` before ``until``; return how many went out."""
        sent = 0
        while sent < requests and self.now < until:
            midnight = datetime.combine(self.now.date() + DAY, time(0, 0), IST)
            share = self.per_day - self.asked - (self._kept_back() if can_wait else 0)
            seconds = (min(until, midnight) - self.now).total_seconds()
            count = max(min(requests - sent, share, round(seconds * PER_SECOND)), 0)
            sent += count
            self.asked += count
            self.now += timedelta(seconds=count / PER_SECOND)
            if sent < requests:  # the share or the time is used up
                self.now = min(until, midnight)
            if self.now >= midnight:
                self.asked = 0
        return sent

    def _kept_back(self) -> int:
        if not self.sessions.is_trading_day(self.now.date()) or self.now.time() >= OPENS:
            return 0
        return EVENING_SHARE + (MORNING_SHARE if self.now.time() < TOKEN_AT else 0)


def dry_run(store: Store, sessions: Sessions, now: datetime, *, per_day: int = PER_DAY) -> str:
    """One stretch: from now, or from the end of the pause it is in, to the next pause or the
    next token. From 16:00 that is the whole night, to 06:00."""
    begins = sessions.may_ask_from(now)
    session = sessions.last_closed(begins)
    token = datetime.combine(begins.date(), TOKEN_AT, IST)
    ends = min(sessions.asks_until(begins), token if begins < token else token + DAY)
    mcx_over = datetime.combine(begins.date(), MCX_OVER, IST)
    works, held = due_works(store, sessions, begins), store.held_all()
    # A run after midnight finds MCX's day over already.
    is_evening = begins < mcx_over < ends
    night = due_works(store, sessions, mcx_over) if is_evening else works
    needs = Counter()
    for work in works:
        needs[work.phase] += _requests(work, held)
    futures = live_futures(store, session, sessions.last_mcx_closed(begins))
    gaps = [*jobs_for(store, lacking(store, futures)), *jobs_back(store, [i for i, _ in futures])]
    needs[Phase.GAPS] = sum(len(job.asks) for job in gaps)
    needs[Phase.MCX] = sum(_requests(w, held) for w in night if w.phase is Phase.MCX)

    clock = _Clock(begins, sessions, per_day, store.requests(begins.date()))
    lines = [
        f"What the job would ask for {session:%A} {session.day} {session:%B %Y}, "
        f"from {begins:%H:%M}. Nothing is asked now.",
        "",
        f"{'':42}{'requests':>10}{'begins':>8}{'ends':>7}",
    ]

    def row(phase: Phase, until: datetime) -> None:
        starts = clock.now
        sent = clock.send(needs[phase], until, can_wait=phase is Phase.REST)
        needs[phase] -= sent
        times = f"{starts:%H:%M}".rjust(8) + f"{clock.now:%H:%M}".rjust(7)
        lines.append(f"{phase.value:42}{sent:>10,}{times}")

    for phase in Phase:
        if needs[phase] and phase not in (Phase.MCX, Phase.REST):
            row(phase, ends)
    if is_evening:
        if needs[Phase.REST] and clock.now < mcx_over:
            row(Phase.REST, mcx_over)
        clock.now = max(clock.now, mcx_over)
    for phase in (Phase.MCX, Phase.REST):
        if needs[phase]:
            row(phase, ends)

    lines += ["", f"At most {PER_SECOND} requests a second and {per_day:,} a day."]
    if left := sum(needs.values()):
        lines.append(f"{left:,} more wait for the next nights or the weekend.")
    lines += ["", "The first to be asked in each:"]
    for phase in Phase:
        titles = [w.title for w in (night if phase is Phase.MCX else works) if w.phase is phase]
        if titles:
            lines.append(f"  {phase.value}: {', '.join(titles[:_EXAMPLES])}")
    return "\n".join(lines)


def _requests(work: Work, held: dict[Key, Held]) -> int:
    return sum(
        len(windows(first_day(held.get(key_of(i), NOTHING), work.through, None), work.through))
        for i in work.items
    )
