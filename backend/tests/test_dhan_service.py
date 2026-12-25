"""The job as a service: the operator's hours, the morning's token, and never dying."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from dhan_world import IST, Clock, at

from app.api.candles import Progress as Known
from app.candles_dhan.order import Phase
from app.candles_dhan.progress import Progress
from app.candles_dhan.run import Report
from app.candles_dhan.service import Service
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.token import NoToken, TokenState
from app.ops.market_overrides import MarketOverrides, SpecialSession

FRI, SAT = date(2026, 12, 25), date(2026, 12, 26)
MON, TUE, WED = date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)


class FakeRun:
    def __init__(self, clock, *reports):
        self.clock = clock
        self.reports = list(reports)
        self.begun: list[str] = []
        self.deadline = None
        # ``stops_at``: the day's number at which the first run stops.
        self.full_at, self.stops_at, self.most_a_day = None, None, 100_000

    def once(self):
        self.begun.append(datetime.fromtimestamp(self.clock.now, IST).strftime("%a %H:%M"))
        self.full_at, self.stops_at = self.stops_at, None
        report = self.reports.pop(0) if self.reports else Report()
        if isinstance(report, Exception):
            raise report
        report.session = MON
        return report


class FakeKeeper:
    def __init__(self, clock):
        self.clock = clock
        self.failures = []
        self.renewed: list[str] = []
        self.told = TokenState("none")

    def renew(self):
        self.renewed.append(datetime.fromtimestamp(self.clock.now, IST).strftime("%a %H:%M:%S"))
        if self.failures:
            raise self.failures.pop(0)

    def status(self):
        return self.told


class Desk:
    def __init__(self, root, now, *reports, sessions=None, progress=None):
        self.clock = Clock(now)
        self.run = FakeRun(self.clock, *reports)
        self.keeper = FakeKeeper(self.clock)
        self.said: list[str] = []
        self.root = root
        self.service = Service(
            self.run,
            self.keeper,
            sessions or Sessions(frozenset({FRI})),
            root / "last-run.json",
            waiting=lambda: ["EQUITY NSE 2026 2026-12-28: 3 not answered"],
            progress=progress,
            clock=self.clock,
            sleep=self.clock.sleep,
            say=self.said.append,
        )

    def until(self, day, clock):
        end = at(day, clock)
        while self.clock.now < end:
            wake = self.service.step()
            assert wake > self.clock.now
            self.clock.now = min(wake, end)


def test_an_ordinary_day_asks_at_four_and_again_once_mcx_is_done(tmp_path):
    desk = Desk(tmp_path, at(MON, "10:00"))

    desk.until(TUE, "16:30")

    assert desk.run.begun == ["Mon 16:00", "Mon 23:56", "Tue 08:31", "Tue 16:00"]
    assert desk.keeper.renewed == ["Tue 08:31:37"]


def _forever(desk, *, stop_at, raise_at=None, most=120_000) -> None:
    """Run the service itself, while the operator changes the day's requests at a moment."""
    sleep = desk.clock.sleep

    def slept(seconds):
        sleep(seconds)
        if raise_at is not None and desk.clock.now >= raise_at:
            desk.run.most_a_day = most

    desk.service._sleep = slept
    desk.service.forever(lambda: desk.clock.now >= stop_at)


def test_a_full_day_goes_on_within_a_quarter_of_a_minute_once_more_is_allowed(tmp_path):
    full = Report(stopped="100,000 requests were asked", resume_at=at(SAT, "23:59"))
    desk = Desk(tmp_path, at(SAT, "11:00"), full)
    desk.run.stops_at = 100_000

    _forever(desk, stop_at=at(SAT, "14:00"), raise_at=at(SAT, "13:00"))

    assert desk.run.begun[:2] == ["Sat 11:00", "Sat 13:00"]
    assert any("up to 120,000 requests a day now" in line for line in desk.said)


def test_a_number_raised_while_the_run_was_still_ending_counts_as_well(tmp_path):
    """The files are written after the last request, and that can take many minutes."""
    full = Report(stopped="100,000 requests were asked", resume_at=at(SAT, "23:59"))
    desk = Desk(tmp_path, at(SAT, "11:00"), full)
    desk.run.stops_at, desk.run.most_a_day = 100_000, 110_000

    _forever(desk, stop_at=at(SAT, "11:01"))

    assert desk.run.begun[:2] == ["Sat 11:00", "Sat 11:00"]


def test_a_raised_number_in_a_pause_wakes_the_job_once_and_not_all_the_time(tmp_path):
    """The night stopped for its share. The next step falls into the pause, where nothing runs."""
    full = Report(stopped="64,300 requests are kept", resume_at=at(TUE, "08:31"))
    desk = Desk(tmp_path, at(TUE, "05:59"), full)
    desk.run.stops_at = 100_000
    steps, step = [], desk.service.step
    desk.service.step = lambda: steps.append(desk.clock.now) or step()

    _forever(desk, stop_at=at(TUE, "12:00"), raise_at=at(TUE, "06:01"))

    assert desk.run.begun == ["Tue 05:59", "Tue 08:31"]
    assert len(steps) < 6


@pytest.mark.parametrize(("full_at", "most"), [(100_000, 60_000), (None, 120_000)])
def test_a_lower_number_or_another_reason_to_wait_wakes_nobody(tmp_path, full_at, most):
    full = Report(stopped="why ever", resume_at=at(SAT, "15:00"))
    desk = Desk(tmp_path, at(SAT, "11:00"), full)
    desk.run.stops_at = full_at

    _forever(desk, stop_at=at(SAT, "14:00"), raise_at=at(SAT, "12:00"), most=most)

    assert desk.run.begun == ["Sat 11:00"]


def test_nothing_begins_in_the_markets_hours_but_a_holiday_has_none(tmp_path):
    desk = Desk(tmp_path, at(FRI, "10:00"))

    desk.until(FRI, "15:00")

    assert desk.run.begun == ["Fri 10:00"]


def test_the_weekend_goes_on_with_what_is_left(tmp_path):
    full = Report(stopped="80,000 requests were asked", resume_at=at(SAT, "10:15"))
    desk = Desk(tmp_path, at(SAT, "09:30"), full)

    desk.until(MON, "08:50")

    assert desk.run.begun[:2] == ["Sat 09:30", "Sat 10:15"]
    assert "Sun 08:31" in desk.run.begun
    assert desk.keeper.renewed == ["Sun 08:31:37", "Mon 08:31:37"]


def test_a_run_is_told_to_end_for_the_mornings_token(tmp_path):
    desk = Desk(tmp_path, at(TUE, "00:10"))

    desk.service.step()

    assert desk.run.deadline == at(TUE, "08:31") + 37


def test_a_token_that_is_not_there_yet_is_asked_for_when_the_service_said(tmp_path):
    desk = Desk(tmp_path, at(TUE, "08:30"))
    desk.keeper.failures = [
        NoToken("the service has none yet", at(TUE, "08:41")),
        NoToken("the service has none yet", at(TUE, "09:20")),  # in the market's hours
    ]

    desk.until(TUE, "16:10")

    assert desk.keeper.renewed == ["Tue 08:31:37", "Tue 08:41:00", "Tue 09:20:00"]
    assert desk.run.begun[-1] == "Tue 16:00"
    assert not any("Tue 09" in moment for moment in desk.run.begun)
    assert any("none yet" in line for line in desk.said)


@pytest.mark.parametrize("day", [SAT, date(2026, 12, 27), FRI])
def test_the_token_is_fetched_on_weekends_and_holidays_too(tmp_path, day):
    desk = Desk(tmp_path, at(day, "08:00"))

    desk.until(day, "09:00")

    assert [moment[4:] for moment in desk.keeper.renewed] == ["08:31:37"]


def test_a_refused_code_is_not_sent_again_until_a_token_is_needed(tmp_path):
    desk = Desk(tmp_path, at(TUE, "08:30"))
    desk.keeper.failures = [NoToken("the service refused the code", None)]

    desk.until(TUE, "23:00")

    assert desk.keeper.renewed == ["Tue 08:31:37"]


def test_a_halt_without_a_time_waits_for_the_next_natural_moment(tmp_path):
    desk = Desk(tmp_path, at(MON, "16:00"), Report(stopped="the code was refused"))

    desk.until(TUE, "00:00")

    assert desk.run.begun == ["Mon 16:00", "Mon 23:56"]


def test_an_unforeseen_error_is_logged_and_tried_again_later(tmp_path):
    desk = Desk(tmp_path, at(MON, "16:00"), OSError("disk full"))

    desk.clock.now = desk.service.step()
    kept = json.loads((tmp_path / "last-run.json").read_text())
    assert "disk full" in kept["stopped"]

    desk.until(MON, "17:00")
    assert desk.run.begun[:2] == ["Mon 16:00", "Mon 16:10"]
    assert any("disk full" in line for line in desk.said)


def test_a_report_that_cannot_be_written_does_not_end_the_service(tmp_path, monkeypatch):
    def refuse(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("app.candles_dhan.service.write_json", refuse)
    desk = Desk(tmp_path, at(MON, "16:00"))

    assert desk.service.step() > desk.clock.now
    assert any("No space left" in line for line in desk.said)


def test_the_last_run_is_kept_for_the_status_command(tmp_path):
    report = Report(
        asked=1_234,
        phases={Phase.SPOTS: Counter({"asked": 2, "with candles": 1})},
        notes=["a note"],
        failed=["NSE_EQ 1 A"],
    )
    desk = Desk(tmp_path, at(MON, "16:00"), report)
    desk.service.step()

    kept = json.loads((tmp_path / "last-run.json").read_text())

    assert (kept["session"], kept["asked"]) == ("2026-12-28", 1_234)
    assert kept["phases"] == {"index spots": {"asked": 2, "with candles": 1}}
    assert kept["waiting"] == ["EQUITY NSE 2026 2026-12-28: 3 not answered"]
    text = "\n".join(desk.said)
    for words in ("1,234", "a note", "NSE_EQ 1 A", "3 not answered"):
        assert words in text


@pytest.mark.parametrize("resume", [0.0, None])
def test_a_time_that_has_passed_never_makes_a_busy_loop(tmp_path, resume):
    desk = Desk(tmp_path, at(MON, "16:00"), Report(stopped="x", resume_at=resume))

    assert desk.service.step() >= desk.clock.now + 1


def test_a_week_that_cannot_be_counted_does_not_end_the_service(tmp_path):
    def fail():
        raise RuntimeError("database disk image is malformed")

    desk = Desk(tmp_path, at(MON, "16:00"))
    desk.service._week = fail

    assert desk.service.step() > desk.clock.now
    assert any("week could not be counted" in line for line in desk.said)
    assert json.loads((tmp_path / "last-run.json").read_text())["week"] is None


def test_a_run_that_ends_at_six_goes_on_with_the_token(tmp_path):
    night = Report(stopped="the night's download is over", resume_at=at(TUE, "08:31") + 37)
    desk = Desk(tmp_path, at(TUE, "00:30"), night)

    desk.until(TUE, "09:30")

    assert desk.run.begun == ["Tue 00:30", "Tue 08:31"]
    assert desk.keeper.renewed == ["Tue 08:31:37"]


@pytest.mark.parametrize(
    ("day", "clock", "begun"),
    [(TUE, "07:00", "Tue 08:31"), (SAT, "07:00", "Sat 07:00"), (SAT, "07:30", "Sat 08:31")],
)
def test_nothing_begins_between_the_nights_end_and_the_token(tmp_path, day, clock, begun):
    """On a free day the night ends later, and the operator's login is left alone all the same."""
    desk = Desk(tmp_path, at(day, clock))

    desk.until(day, "08:40")

    assert desk.run.begun[0] == begun
    assert desk.keeper.renewed[0].endswith("08:31:37")


@pytest.mark.parametrize(
    ("day", "clock", "pause", "until"),
    [
        (TUE, "07:00", "morning", at(TUE, "08:31") + 37),
        (TUE, "10:00", "market", at(TUE, "16:00")),
    ],
)
def test_the_dashboard_is_told_which_pause_it_is(tmp_path, day, clock, pause, until):
    seen = []
    progress = Progress(tmp_path / "progress.json", clock=lambda: at(day, clock))
    write = progress.write

    def keep(**given):
        write(**given)
        seen.append(json.loads((tmp_path / "progress.json").read_text()))

    progress.write = keep
    desk = Desk(tmp_path, at(day, clock), progress=progress)
    done = iter([False, True])

    desk.service.forever(lambda: next(done))

    told = Known.model_validate(seen[0])
    assert (told.state, told.pause, told.until_ms) == ("quiet", pause, until * 1_000)
    assert Known.model_validate(seen[-1]).pause is None


def test_the_dashboard_is_told_the_token_and_the_days_hours(tmp_path):
    progress = Progress(tmp_path / "progress.json", clock=lambda: at(TUE, "17:00"))
    desk = Desk(tmp_path, at(TUE, "17:00"), progress=progress)
    desk.keeper.told = TokenState("held", at(TUE, "08:31") + 38, at(WED, "08:30"))

    progress.write()

    told = Known.model_validate(json.loads((tmp_path / "progress.json").read_text()))
    assert told.token.model_dump() == {
        "state": "held",
        "fetched_at_ms": (at(TUE, "08:31") + 38) * 1_000,
        "ends_at_ms": at(WED, "08:30") * 1_000,
        "next_at_ms": (at(WED, "08:31") + 37) * 1_000,
        "why": None,
    }
    assert told.hours.model_dump() == {
        "token_at": "08:31:37",
        "pause_from": "09:00",
        "pause_until": "16:00",
        "ends_at": "06:00",
        "ends_tomorrow": "06:00",
        "pauses_today": True,
    }
    # The evening before a holiday goes on past six, and so does the holiday's morning.
    for day, ends in ((24, ("06:00", "07:30")), (26, ("07:30", "07:30")), (27, ("07:30", "06:00"))):
        desk.clock.now = at(date(2026, 12, day), "20:00")
        hours = desk.service._told_hours()
        assert (hours["ends_at"], hours["ends_tomorrow"]) == ends


def test_a_token_that_is_awaited_is_told_with_its_next_try(tmp_path):
    progress = Progress(tmp_path / "progress.json", clock=lambda: at(TUE, "08:32"))
    desk = Desk(tmp_path, at(TUE, "08:30"), progress=progress)
    desk.keeper.failures = [NoToken("the service has none yet", at(TUE, "08:41"))]
    desk.keeper.told = TokenState("waiting", again_at=at(TUE, "08:41"), why="none yet")

    desk.until(TUE, "08:33")
    progress.write()

    told = Known.model_validate(json.loads((tmp_path / "progress.json").read_text())).token
    assert (told.state, told.next_at_ms, told.why) == (
        "waiting",
        at(TUE, "08:41") * 1_000,
        "none yet",
    )


def test_a_token_that_cannot_be_told_spoils_nothing(tmp_path):
    progress = Progress(tmp_path / "progress.json", clock=lambda: at(TUE, "17:00"))
    desk = Desk(tmp_path, at(TUE, "17:00"), progress=progress)
    desk.keeper.status = lambda: 1 / 0

    progress.write()

    told = Known.model_validate(json.loads((tmp_path / "progress.json").read_text()))
    assert told.token is None and told.hours is not None


def test_the_token_comes_in_time_although_the_market_opens_before_it(tmp_path):
    """A special session early in the day: its pause follows the morning's at once."""
    early = MarketOverrides(
        special_sessions=(SpecialSession.create(str(TUE), "08:00", "09:00", "06:00"),)
    )
    sessions = Sessions(dashboard=SimpleNamespace(load=lambda: early))
    desk = Desk(tmp_path, at(TUE, "07:00"), sessions=sessions)

    desk.until(TUE, "16:10")

    assert desk.keeper.renewed == ["Tue 08:31:37"]
    assert desk.run.begun == ["Tue 16:00"]


def test_a_run_that_failed_does_not_make_the_token_late(tmp_path):
    desk = Desk(tmp_path, at(SAT, "08:25"), OSError("disk full"))

    desk.until(SAT, "08:33")

    assert desk.keeper.renewed == ["Sat 08:31:37"]
