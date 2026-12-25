"""The holidays and special sessions the operator enters on the dashboard reach the job."""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import pytest
from dhan_world import IST, at
from test_dhan_run import Bench, _add_far_expiries, _rows
from test_dhan_service import Desk

from app.candles_dhan.sessions import ClosedHours, Sessions
from app.candles_dhan.settings import CandleSettings
from app.ops import candle_progress, market_overrides
from app.ops.market_overrides import (
    Holiday,
    MarketOverrides,
    MarketOverrideStore,
    SpecialSession,
)

COMPOSE = Path(__file__).parents[2] / "release_manager/stacks/data_downloader/docker-compose.yml"
TUESDAY, SUNDAY = "2027-01-26", "2027-01-31"


@pytest.fixture(autouse=True)
def _look_every_time(monkeypatch):
    monkeypatch.setattr(market_overrides, "RECHECK_INTERVAL_S", -1.0)


class Dashboard:
    """The backend's side: it saves, and the job reads the copy."""

    def __init__(self, folder: Path):
        self.copy = folder / "shared" / "market_calendar.json"
        self._store = MarketOverrideStore(folder / "own.json", copy_path=self.copy)

    def enter(self, *days: Holiday | SpecialSession) -> None:
        entered = MarketOverrides()
        for day in days:
            is_holiday = isinstance(day, Holiday)
            entered = entered.with_holiday(day) if is_holiday else entered.with_special(day)
        self._store.save(entered)


@pytest.fixture
def dashboard(tmp_path) -> Dashboard:
    return Dashboard(tmp_path)


def _sessions(dashboard: Dashboard, **given) -> Sessions:
    return Sessions(**given, dashboard=MarketOverrideStore(dashboard.copy))


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=IST)


def test_a_holiday_entered_while_the_job_runs_opens_its_door(dashboard):
    sessions = _sessions(dashboard)
    noon = _at(f"{TUESDAY}T12:00")
    with pytest.raises(ClosedHours):
        sessions.check_open(noon)

    dashboard.enter(Holiday.create(TUESDAY, "Republic Day"))

    sessions.check_open(noon)
    assert sessions.last_closed(_at(f"{TUESDAY}T20:00")) == date(2027, 1, 25)
    assert sessions.is_mcx_day(date(2027, 1, 26))  # MCX trades on some of NSE's holidays

    dashboard.enter()

    assert sessions.is_quiet(noon)


def test_a_special_session_entered_while_the_job_runs_shuts_it(dashboard):
    sessions = _sessions(dashboard)
    noon = _at(f"{SUNDAY}T12:00")
    sessions.check_open(noon)

    dashboard.enter(SpecialSession.create(SUNDAY, "09:15", "15:30"))

    with pytest.raises(ClosedHours) as shut:
        sessions.check_open(noon)
    assert shut.value.until == _at(f"{SUNDAY}T16:00")
    assert sessions.last_closed(_at(f"{SUNDAY}T16:00")) == date(2027, 1, 31)
    assert sessions.is_mcx_day(date(2027, 1, 31))


@pytest.mark.parametrize(
    ("hours", "quiet_from", "over"),
    [
        (("09:15", "15:30"), "08:55", "16:00"),
        (("10:00", "11:00"), "08:59", "16:00"),  # never shorter than an ordinary day
        (("18:00", "19:15"), "08:59", "19:45"),  # muhurat trading in the evening
        (("22:00", "23:30"), "08:59", "23:56"),
        (("08:00", "09:00"), "07:40", "16:00"),
    ],
)
def test_the_hours_of_a_special_session_are_quiet_however_late(dashboard, hours, quiet_from, over):
    dashboard.enter(SpecialSession.create(SUNDAY, *hours, "06:00"))
    sessions, day = _sessions(dashboard), date(2027, 1, 31)

    first, last = sessions.quiet_hours(day)

    assert (f"{first:%H:%M}", f"{last:%H:%M}") == (quiet_from, over)
    before = _at(f"{SUNDAY}T{over}") - datetime.resolution
    assert sessions.is_quiet(before)
    assert sessions.last_closed(before) < day
    assert sessions.last_closed(_at(f"{SUNDAY}T{over}")) == day


def test_the_dashboards_days_are_added_to_those_of_the_settings(dashboard):
    dashboard.enter(Holiday.create(TUESDAY), SpecialSession.create("2027-03-26", "09:15", "15:30"))
    good_friday, budget = date(2027, 3, 26), date(2027, 1, 31)

    sessions = _sessions(dashboard, holidays=frozenset({good_friday}), special=frozenset({budget}))

    assert not sessions.is_trading_day(date(2027, 1, 26))
    assert sessions.is_trading_day(budget)
    # As in the live capture: a special session opens a holiday.
    assert sessions.is_trading_day(good_friday)


def test_without_the_file_the_settings_alone_count(dashboard):
    sessions = _sessions(dashboard, holidays=frozenset({date(2027, 1, 26)}))

    assert not sessions.is_trading_day(date(2027, 1, 26))
    assert sessions.is_trading_day(date(2027, 1, 27))


def test_a_file_that_was_damaged_does_not_change_the_hours(dashboard):
    dashboard.enter(SpecialSession.create(SUNDAY, "09:15", "15:30"))
    sessions = _sessions(dashboard)
    assert sessions.is_quiet(_at(f"{SUNDAY}T12:00"))

    dashboard.copy.write_text("{half a fi")

    assert sessions.is_quiet(_at(f"{SUNDAY}T12:00"))


def test_the_service_waits_for_the_end_of_a_late_session(dashboard, tmp_path):
    dashboard.enter(SpecialSession.create("2026-12-27", "18:00", "19:15"))
    desk = Desk(tmp_path, at("2026-12-27", "10:00"), sessions=_sessions(dashboard))

    desk.until("2026-12-27", "23:00")

    assert desk.run.begun == ["Sun 19:45"]


def test_the_evenings_share_is_kept_until_a_late_session_is_over(dashboard, tmp_path):
    dashboard.enter(SpecialSession.create("2026-12-30", "18:00", "19:15"))
    now = at("2026-12-30", "08:32")
    bench = Bench(tmp_path / "job", now, sessions=_sessions(dashboard), per_day=60_020)
    _add_far_expiries(bench, 400)

    report = bench.run.once()
    bench.store.close()

    assert "60,000 requests are kept" in report.stopped
    assert report.resume_at == at("2026-12-30", "19:45")


def test_a_special_session_entered_during_a_run_ends_it_at_the_next_request(dashboard, tmp_path):
    saturday = "2027-01-02"
    bench = Bench(tmp_path / "job", at(saturday, "10:00"), sessions=_sessions(dashboard))
    for security, price in ((13, 25_300.0), (21, 14.0)):
        bench.dhan.candles["IDX_I", security] += _rows(date(2027, 1, 1), price)
    entry = SpecialSession.create(saturday, "09:15", "15:30")
    bench.dhan.before = lambda ask, token: dashboard.enter(entry)

    report = bench.run.once()
    bench.store.close()

    assert len(bench.dhan.asked) == 1
    assert report.stopped == "the market's hours begin"
    assert report.resume_at == at(saturday, "16:00")


def test_the_settings_give_every_part_of_the_job_the_same_days(dashboard, monkeypatch):
    monkeypatch.delenv("MARKET_HOLIDAYS", raising=False)
    monkeypatch.setenv("MARKET_CALENDAR_FILE", str(dashboard.copy))
    settings = CandleSettings(_env_file=None)

    dashboard.enter(Holiday.create(TUESDAY))

    assert settings.sessions is settings.sessions  # one reader, not one for each request
    assert not settings.sessions.is_trading_day(date(2027, 1, 26))


@pytest.mark.parametrize("value", [None, ""])
def test_no_file_is_a_setting_too(monkeypatch, value):
    monkeypatch.delenv("MARKET_CALENDAR_FILE", raising=False)
    if value is not None:
        monkeypatch.setenv("MARKET_CALENDAR_FILE", value)

    assert CandleSettings(_env_file=None).sessions.dashboard is None


def test_the_jobs_container_sees_two_small_folders_of_the_live_data_and_writes_one():
    """Beside the calendar lie the broker's session and the instrument state."""
    block = COMPOSE.read_text().split("\n  candles:\n")[1].split("\nnetworks:")[0]
    [_, candles, calendar, progress] = re.split(r"\n      - type: bind\n", block)

    assert "source: /srv/data/DATA_DOWNLOADER/OHLC\n" in candles
    folder = market_overrides.default_copy_path(Path("LIVE/_state")).parent
    source = re.search(r"source: (.+)\n", calendar).group(1)
    assert source.startswith("${MARKET_DATA_PATH")
    assert source.endswith(f"}}/{folder.relative_to('LIVE')}")
    # Made by Docker the folder would be root's, and the backend could not write into it.
    assert re.search(r"depends_on:\n +backend:\n +condition: service_healthy", block)
    target = re.search(r"target: (\S+)\n", calendar).group(1)
    assert "read_only: true" in calendar
    assert f"MARKET_CALENDAR_FILE: {target}/{market_overrides.OVERRIDES_FILENAME}\n" in block
    folder = candle_progress.progress_path(Path("LIVE/_state")).parent
    source = re.search(r"source: (.+)\n", progress).group(1)
    assert source.startswith("${MARKET_DATA_PATH")
    assert source.endswith(f"}}/{folder.relative_to('LIVE')}")
    target = re.search(r"target: (\S+)\n", progress).group(1)
    assert "read_only" not in progress.split("tmpfs:")[0]
    assert f"DHAN_PROGRESS_FILE: {target}/{candle_progress.PROGRESS_FILENAME}\n" in block
    assert re.search(r"group_add:\n +- \"\$\{APP_GID:-10001\}\"", block)
