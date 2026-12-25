"""The job as a service: the operator's hours, the morning's token, and never dying."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime

import pytest
from dhan_world import IST, Clock, at

from app.candles_dhan.order import Phase
from app.candles_dhan.run import Report
from app.candles_dhan.service import Service
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.token import NoToken

FRI, SAT = date(2026, 12, 25), date(2026, 12, 26)
MON, TUE = date(2026, 12, 28), date(2026, 12, 29)


class FakeRun:
    def __init__(self, clock, *reports):
        self.clock = clock
        self.reports = list(reports)
        self.begun: list[str] = []
        self.deadline = None

    def once(self):
        self.begun.append(datetime.fromtimestamp(self.clock.now, IST).strftime("%a %H:%M"))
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

    def renew(self):
        self.renewed.append(datetime.fromtimestamp(self.clock.now, IST).strftime("%a %H:%M:%S"))
        if self.failures:
            raise self.failures.pop(0)


class Desk:
    def __init__(self, root, now, *reports, sessions=None):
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
