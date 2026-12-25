"""The job's commands: ``python -m app.candles_dhan <command>``.

serve     run every evening and weekend, as the container does
plan      the dry run: what the next session would ask; no account, nothing asked
trial     a small or whole night into a folder of its own, compared with FYERS
compare   a trial day against FYERS' files of the same day
futures   whose candles the trial's live futures hold before the last expiry
nightly   a night's files beside FYERS', compared; the job starts it by itself
status    the last run in a few lines, and whether the week is complete
"""

from __future__ import annotations

import argparse
import fcntl
import logging
import os
import signal
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

from pydantic import ValidationError

from app.candles_dhan.beyond import Beyond
from app.candles_dhan.blockwatch import BlockWatch
from app.candles_dhan.build import DayBuilder
from app.candles_dhan.client import DhanClient
from app.candles_dhan.compare import compare
from app.candles_dhan.dayfile import TIMEFRAME
from app.candles_dhan.dry import dry_run
from app.candles_dhan.fetch import fetch_list
from app.candles_dhan.files import read_json
from app.candles_dhan.instruments import INDEX, Instrument, ListError
from app.candles_dhan.ist import IST, days_between, ist_day, ist_time
from app.candles_dhan.nightly import looks
from app.candles_dhan.nightly.standing import standing
from app.candles_dhan.nightly.watch import Watch, step_back
from app.candles_dhan.order import Phase, Work
from app.candles_dhan.pace import Pace
from app.candles_dhan.progress import Progress, State
from app.candles_dhan.ranks import whose_candles
from app.candles_dhan.report import as_json, as_text
from app.candles_dhan.restarts import note_asked, restarts_at_start, words
from app.candles_dhan.run import Run
from app.candles_dhan.service import Service
from app.candles_dhan.sessions import ClosedHours
from app.candles_dhan.settings import CandleSettings
from app.candles_dhan.store import STATE, Store, StoreError
from app.candles_dhan.token import TokenKeeper
from app.candles_dhan.week import Week, last_weeks, together, week_of
from app.token_service.client import TokenRequest

logger = logging.getLogger("candles_dhan")

ACCOUNT_NAMES = (
    "DHAN_CLIENT_ID",
    "DHAN_TOKEN_BROKER_TOTP_SEED",
    "DHAN_TOKEN_BROKER_CF_CLIENT_ID",
    "DHAN_TOKEN_BROKER_CF_CLIENT_SECRET",
)
TRIAL = Path("_trial") / "dhan"
HOLD = STATE / "token-hold.json"
WARNING = STATE / "block-warning.json"
BEYOND = STATE / "over-100000.json"
LAST_RUN = STATE / "last-run.json"
# Two indices, a stock with an odd name, two that were split lately, two commodities.
TRIAL_NAMES = (
    "NIFTY",
    "SENSEX",
    "BANKNIFTY",
    "RELIANCE",
    "M&M",
    "TECHM",
    "BOSCHLTD",
    "CRUDEOIL",
    "GOLD",
)
TRIAL_SESSIONS_BACK = 2
_NOT_IN_A_SMALL_TRIAL = frozenset({Phase.LATER, Phase.GAPS, Phase.REST})
# A trial is watched: it does not sit waiting for longer than this.
MOST_TRIAL_WAIT_SECONDS = 20 * 60.0
OK, NOT_DONE, REFUSED = 0, 1, 2


@dataclass
class Tools:
    """What the commands reach the world with; the tests bring their own."""

    # Both are given the door that is shut in the market's hours.
    fetch_list: Callable[[Callable[[], None]], bytes] = fetch_list
    client: Callable[[Callable[[], None]], object] = DhanClient
    keeper: Callable[[TokenRequest, Path], object] = TokenKeeper
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], object] | None = None
    say: Callable[[str], None] = logger.info
    stopping: Callable[[], bool] | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    # What starts the nightly comparison beside the job, and what makes it give way.
    watch: Callable[[CandleSettings, Tools], Watch] = field(
        default_factory=lambda: _watch_the_nights
    )
    step_back: Callable[[], None] = step_back

    def wait(self, seconds: float) -> None:
        (self.sleep or self.stop.wait)(seconds)

    def is_stopping(self) -> bool:
        return self.stopping() if self.stopping else self.stop.is_set()


class Refused(Exception):
    """The command cannot start; the message says why."""


def main(argv: list[str] | None = None, tools: Tools | None = None) -> int:
    options = _parser().parse_args(argv)
    if tools is None:
        _log_to_stdout()
        tools = Tools()
    # The folder is shared: files 664, folders 775, as tools/fyers writes them.
    os.umask(0o002)
    try:
        return options.command(options, _settings(), tools)
    except (Refused, StoreError) as exc:
        tools.say(str(exc))
        return REFUSED


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.candles_dhan")
    commands = parser.add_subparsers(required=True)

    serve = commands.add_parser("serve", help="run every evening and weekend")
    serve.set_defaults(command=_serve)

    plan = commands.add_parser("plan", help="what the next session would ask; nothing is asked")
    plan.add_argument("--list", type=Path, help="Dhan's list from disk in place of its public one")
    plan.add_argument("--at", type=datetime.fromisoformat, help="as if it were then (IST)")
    plan.set_defaults(command=_plan)

    trial = commands.add_parser("trial", help="a night into a folder of its own, then compared")
    trial.add_argument("--into", type=Path, help=f"default: {TRIAL} in the candle folder")
    trial.add_argument("--from", dest="since", type=date.fromisoformat, help="first day to write")
    trial.add_argument("--whole", action="store_true", help="everything a real night asks")
    trial.set_defaults(command=_trial)

    against = commands.add_parser("compare", help="a trial day against FYERS' files")
    against.add_argument("--day", type=date.fromisoformat, required=True)
    against.add_argument("--into", type=Path, help="the trial's folder")
    against.set_defaults(command=_compare)

    futures = commands.add_parser("futures", help="whose candles a trial's live futures hold")
    futures.add_argument("--into", type=Path, help="the trial's folder")
    futures.set_defaults(command=_futures)

    nightly = commands.add_parser("nightly", help="a night's files against FYERS'")
    nightly.add_argument("--day", type=date.fromisoformat, help="default: the last session")
    nightly.add_argument("--into", type=Path, help=f"default: {looks.FOLDER} in the candle folder")
    nightly.add_argument("--show", action="store_true", help="the last report; nothing is read")
    nightly.set_defaults(command=_nightly)

    status = commands.add_parser("status", help="the last run in a few lines")
    status.set_defaults(command=_status)
    return parser


# --- the commands ---------------------------------------------------------------------------


def _serve(options, settings: CandleSettings, tools: Tools) -> int:
    root = settings.dhan_candles_path
    _check_folder(root)
    request = settings.token_request()
    progress = Progress(
        settings.dhan_progress_file, writes_from=settings.dhan_candles_from, clock=tools.clock
    )
    if request is None:
        progress.state(State.NO_ACCOUNT)
        tools.say(f"{', '.join(ACCOUNT_NAMES)} are not set: the candle job has nothing to do")
        while not tools.is_stopping():
            tools.wait(3_600)
        return OK
    tools.say(_from_the_dashboard(settings, ist_day(tools.clock())))
    with (
        asking(root),
        _hearing_a_stop(settings.dhan_progress_file, tools) as runs,
        Store(root) as store,
    ):
        _tell_restarts(settings, progress, tools)
        builder = _builder(settings, tools, store, root, since=settings.dhan_candles_from)

        def week() -> Week:
            now = ist_time(tools.clock())
            return week_of(store, settings.sessions, now, waiting=builder.waiting)

        progress.week = week
        run = _run(settings, tools, store, builder, request, progress=progress)
        runs.append(run)
        watch = tools.watch(settings, tools)
        service = Service(
            run,
            run.keeper,
            settings.sessions,
            root / LAST_RUN,
            waiting=lambda: builder.waiting,
            week=week,
            progress=progress,
            clock=tools.clock,
            sleep=tools.wait,
            say=tools.say,
        )
        watch.begin()
        try:
            service.forever(tools.is_stopping)
        finally:
            watch.end()
    return OK


def _plan(options, settings: CandleSettings, tools: Tools) -> int:
    now = options.at.replace(tzinfo=IST) if options.at else ist_time(tools.clock())
    try:
        with tempfile.TemporaryDirectory() as folder:
            _copy_index(settings.dhan_candles_path, Path(folder))
            with Store(Path(folder)) as store:
                _learn_list(options, settings, tools, store, now.date())
                per_day = settings.request_cap.load()
                tools.say(dry_run(store, settings.sessions, now, per_day=per_day))
    except (ListError, OSError) as exc:
        raise Refused(f"Dhan's instrument list could not be read ({exc})") from exc
    return OK


def _learn_list(options, settings: CandleSettings, tools: Tools, store: Store, today: date) -> None:
    """Dhan's list for the dry run: from disk, its public one, or the job's own."""
    try:
        data = (
            options.list.read_bytes() if options.list else tools.fetch_list(_door(settings, tools))
        )
    except ClosedHours as exc:
        newest = store.newest_list()
        if newest is None:
            raise Refused(f"{exc}, not even Dhan's list; give one from disk with --list") from exc
        tools.say(f"{exc}: counted with the list of {newest}")
        return
    store.save_list(today, data)


def _trial(options, settings: CandleSettings, tools: Tools) -> int:
    root = settings.dhan_candles_path
    into = (options.into or root / TRIAL).resolve()
    if into == root.resolve():
        raise Refused("the trial needs a folder of its own, not the one StrategySpace reads")
    request = settings.token_request()
    if request is None:
        raise Refused(f"{', '.join(ACCOUNT_NAMES)} are not set: the trial needs the account")
    sessions = settings.sessions
    # Some days back, so that there are days FYERS has written to compare with.
    since = options.since or sessions.sessions_back(ist_time(tools.clock()), TRIAL_SESSIONS_BACK)
    with asking(root), Store(into) as store:
        wanted = None if options.whole else _is_in_trial
        builder = _builder(
            settings, tools, store, into, since=since, keep_answers=True, only=wanted
        )
        narrow = None if options.whole else _narrowed
        run = _run(settings, tools, store, builder, request, only=narrow)
        if not _until_done(run, builder, tools):
            return NOT_DONE
        futures = whose_candles(store, root).text()
    for day in days_between(since, ist_day(tools.clock())):
        if sessions.is_trading_day(day):
            tools.say(compare(into, root, day).text())
    tools.say(futures)
    return OK


def _until_done(run: Run, builder: DayBuilder, tools: Tools) -> bool:
    while True:
        report = run.once()
        tools.say(as_text(as_json(report, builder.waiting)))
        if report.stopped is None:
            return True
        wait = (report.resume_at or 0) - tools.clock()
        if report.resume_at is None or wait > MOST_TRIAL_WAIT_SECONDS:
            return False
        tools.wait(max(wait, 1.0))


def _compare(options, settings: CandleSettings, tools: Tools) -> int:
    root = settings.dhan_candles_path
    tools.say(compare(options.into or root / TRIAL, root, options.day).text())
    return OK


def _futures(options, settings: CandleSettings, tools: Tools) -> int:
    root = settings.dhan_candles_path
    into = options.into or root / TRIAL
    if not (into / STATE).is_dir():
        raise Refused(f"{into} holds no trial")
    with Store(into) as store:
        tools.say(whose_candles(store, root).text())
    return OK


def _nightly(options, settings: CandleSettings, tools: Tools) -> int:
    root = settings.dhan_candles_path
    into = (options.into or root / looks.FOLDER).resolve()
    if into == root.resolve():
        raise Refused("the comparison needs a folder of its own, not the one StrategySpace reads")
    if options.show:
        return _show(options, into, tools)
    now = ist_time(tools.clock())
    day = options.day or settings.sessions.last_closed(now)
    if day > settings.sessions.last_closed(now):
        raise Refused(f"{day} is not over yet")
    if settings.dhan_candles_from is not None and day >= settings.dhan_candles_from:
        raise Refused(f"{day} is the job's own to write, and FYERS has no file to compare with")
    tools.step_back()
    try:
        kept = looks.look_at(root, into, day, settings.sessions, clock=tools.clock, say=tools.say)
    except looks.LookBusy as exc:
        raise Refused(str(exc)) from exc
    tools.say(_in_short(into, kept))
    return OK


def _show(options, into: Path, tools: Tools) -> int:
    days = looks.all_days(into)
    day = options.day or (looks.day_of(days[-1]) if days else None)
    path = looks.report_path(into, day) if day else None
    if path is None or not path.is_file():
        raise Refused(f"no night has been compared yet in {into}")
    tools.say(path.read_text())
    return OK


def _in_short(into: Path, kept: dict) -> str:
    day = looks.day_of(kept)
    points = len(standing(looks.all_days(into)))
    return (
        f"Compared with FYERS: {day}, look {kept['look']}, {points} points in the way of the "
        f"handover. The report: {looks.report_path(into, day)}"
    )


def _status(options, settings: CandleSettings, tools: Tools) -> int:
    kept = read_json(settings.dhan_candles_path / LAST_RUN)
    if kept is None:
        tools.say("The candle job has not run yet.")
    else:
        tools.say(as_text({**kept, "week": None}))
        tools.say(_weeks(settings, tools, kept.get("waiting", [])))
    if settings.token_request() is None:
        tools.say(f"{', '.join(ACCOUNT_NAMES)} are not set.")
    into = settings.dhan_candles_path / looks.FOLDER
    if days := looks.all_days(into):
        tools.say(_in_short(into, days[-1]))
    if settings.dhan_candles_from is None:
        tools.say("DHAN_CANDLES_FROM is not set: answers are kept and no day file is written.")
    else:
        tools.say(f"It writes day files from {settings.dhan_candles_from}.")
    tools.say(_from_the_dashboard(settings, ist_day(tools.clock())))
    return OK


def _from_the_dashboard(settings: CandleSettings, today: date) -> str:
    """Which holidays and special sessions the job has from there, so that a copy that
    never came is seen."""
    path, sessions = settings.market_calendar_file, settings.sessions
    if path is None or not path.is_file():
        return "Holidays: from MARKET_HOLIDAYS alone, nothing from the dashboard has come."
    entered = sessions.entered()
    if errors := sessions.dashboard.errors:
        return f"Holidays: the dashboard's calendar has a fault ({'; '.join(errors)})."
    coming = [
        *(f"holiday {h.date}" for h in entered.holidays if h.date >= str(today)),
        *(
            f"special session {s.date} ({s.open} to {s.close})"
            for s in entered.special_sessions
            if s.date >= str(today)
        ),
    ]
    told = ", ".join(coming) or "no holiday and no special session from today on"
    return f"From the dashboard: {told}."


def _weeks(settings: CandleSettings, tools: Tools, waiting: list[str]) -> str:
    """This week and the last, counted now: a run of many hours may be under way."""
    with tempfile.TemporaryDirectory() as folder:
        _copy_index(settings.dhan_candles_path, Path(folder))
        with Store(Path(folder)) as store:
            now = ist_time(tools.clock())
            return together(last_weeks(store, settings.sessions, now, waiting=waiting))


# --- their parts ------------------------------------------------------------------------------


@contextmanager
def asking(root: Path) -> Iterator[None]:
    """One process asks at a time: Dhan's limits are for the account, not for a process."""
    path = root / STATE / "asking.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("the candle job is already asking; stop it first") from None
        yield


def _run(
    settings: CandleSettings,
    tools: Tools,
    store: Store,
    builder: DayBuilder,
    request: TokenRequest,
    *,
    only: Callable[[Work], Work | None] | None = None,
    progress: Progress | None = None,
) -> Run:
    today, door = ist_day(tools.clock()), _door(settings, tools)
    return Run(
        store,
        tools.client(door),
        tools.keeper(request, settings.dhan_candles_path / HOLD),
        settings.sessions,
        fetch_list=lambda: tools.fetch_list(door),
        files=builder,
        pace=Pace(
            {today: store.requests(today)},
            per_day=settings.request_cap.load,
            clock=tools.clock,
            sleep=tools.wait,
        ),
        # Like the token's hold it is for the account: the job and a trial share it.
        watch=BlockWatch(settings.dhan_candles_path / WARNING, tools.clock),
        beyond=Beyond(settings.dhan_candles_path / BEYOND, tools.clock),
        only=only,
        progress=progress,
        clock=tools.clock,
        sleep=tools.sleep,
        say=tools.say,
    )


def _door(settings: CandleSettings, tools: Tools) -> Callable[[], None]:
    """What every request passes: it raises ``ClosedHours`` in the market's hours."""
    return lambda: settings.sessions.check_open(ist_time(tools.clock()))


def _builder(
    settings: CandleSettings, tools: Tools, store: Store, out: Path, **given
) -> DayBuilder:
    return DayBuilder(store, out, clock=tools.clock, say=tools.say, **given)


def _is_in_trial(item: Instrument) -> bool:
    return item.kind == INDEX or item.name in TRIAL_NAMES


def _narrowed(work: Work) -> Work | None:
    if work.phase in _NOT_IN_A_SMALL_TRIAL:
        return None
    items = tuple(item for item in work.items if _is_in_trial(item))
    return replace(work, items=items) if items else None


def _watch_the_nights(settings: CandleSettings, tools: Tools) -> Watch:
    root = settings.dhan_candles_path
    return Watch(
        root,
        root / looks.FOLDER,
        # Its own, for the job's are read in another thread.
        settings.new_sessions(),
        until=settings.dhan_candles_from,
        clock=tools.clock,
        say=tools.say,
    )


def _check_folder(root: Path) -> None:
    if not (root / TIMEFRAME).is_dir():
        raise Refused(f"{root} holds no {TIMEFRAME} folder: it is not the candle folder")


def _copy_index(root: Path, into: Path) -> None:
    """What the job holds, read beside it while it may be running."""
    source = root / STATE / "store.sqlite"
    if not source.is_file():
        return
    (into / STATE).mkdir(parents=True)
    with (
        sqlite3.connect(f"file:{source}?mode=ro", uri=True) as held,
        sqlite3.connect(into / STATE / "store.sqlite") as copy,
    ):
        held.backup(copy)
        # The answers themselves are not copied, and the dry run needs none.
        copy.execute("DELETE FROM answer")


def _tell_restarts(settings: CandleSettings, progress: Progress, tools: Tools) -> None:
    """Whether the job's last end was one that nobody asked for."""
    now = tools.clock()
    progress.restarts = restarts_at_start(settings.dhan_progress_file, now)
    if progress.restarts and progress.restarts[0].at_ms == int(now * 1_000):
        tools.say(f"started again by itself: {words(progress.restarts[0])}")
    # At once: until then the last picture may say "stopped", and hide an end from here on.
    progress.state(State.WAITING, "it is starting")


@contextmanager
def _hearing_a_stop(picture: Path | None, tools: Tools) -> Iterator[list[Run]]:
    """From here on a signal stops the job in order. A run that is put into the list ends
    after the question in hand."""
    runs: list[Run] = []

    def stop(*_) -> None:
        note_asked(picture)
        tools.stop.set()
        for run in runs:
            run.stop()

    previous = {name: signal.signal(name, stop) for name in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield runs
    finally:
        for name, handler in previous.items():
            signal.signal(name, handler)


def _settings() -> CandleSettings:
    try:
        return CandleSettings()
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        raise Refused("; ".join(error["msg"] for error in errors)) from None


def _log_to_stdout() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%d %b %H:%M:%S"
    )
    for handler in logging.getLogger().handlers:
        # The container's clock is UTC; the operator's day is not.
        handler.formatter.converter = lambda seconds: ist_time(seconds).timetuple()
    logging.getLogger("httpx").setLevel(logging.WARNING)
