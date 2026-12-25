"""The commands the operator types."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime

import dhan_tree as market
import pytest
from dhan_world import IST, Clock, FakeDhan, FakeKeeper, at, listing
from test_dhan_build import _fyers_tree, without_disk_syncs

from app.candles_dhan import cli
from app.candles_dhan.cli import Tools, main
from app.candles_dhan.store import Store
from app.ops.candle_requests import RequestCap
from app.ops.market_overrides import (
    Holiday,
    MarketOverrides,
    MarketOverrideStore,
    SpecialSession,
)

MON = market.DAYS[0]
SEED = base64.b32encode(b"0123456789abcdefghij").decode()


@pytest.fixture(autouse=True)
def _apart(monkeypatch, tmp_path):
    """No .env, no real settings, no disk syncs."""
    without_disk_syncs(monkeypatch)
    monkeypatch.setattr("app.candles_dhan.run.LEAST_FREE_BYTES", 0)
    monkeypatch.chdir(tmp_path)
    for name in (
        "MARKET_HOLIDAYS",
        "MARKET_CALENDAR_FILE",
        "DHAN_CANDLES_FROM",
        "KITE_TOKEN_BROKER_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    for name in cli.ACCOUNT_NAMES:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "ohlc" / "1MIN").mkdir(parents=True)
    monkeypatch.setenv("DHAN_CANDLES_PATH", str(tmp_path / "ohlc"))


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setenv("KITE_TOKEN_BROKER_URL", "https://broker.beonedge.in/api/v1/token")
    values = ("1100000001", SEED, "id.access", "cf-secret")
    for name, value in zip(cli.ACCOUNT_NAMES, values, strict=True):
        monkeypatch.setenv(name, value)


class FakeWatch:
    """In place of the thread that starts the nightly comparison."""

    def __init__(self):
        self.told: list[str] = []

    def begin(self):
        self.told.append("begin")

    def end(self):
        self.told.append("end")


class Bench:
    def __init__(self, now):
        self.clock = Clock(now)
        self.dhan = FakeDhan(market.dhan_candles())
        self.said: list[str] = []
        self.fetched = 0
        self.tools = Tools(
            fetch_list=self._fetch,
            client=self._client,
            keeper=lambda request, hold: FakeKeeper(),
            clock=self.clock,
            sleep=self.clock.sleep,
            say=self.said.append,
            watch=lambda settings, tools: self.watch,
            step_back=lambda: self.stepped_back.append(True),
        )
        self.watch = FakeWatch()
        self.stepped_back: list[bool] = []

    def _client(self, door):
        return self.dhan

    def _fetch(self, door):
        door()
        self.fetched += 1
        return listing(market.dhan_rows(MON)).encode()

    def run(self, *argv) -> int:
        return main(list(argv), self.tools)

    @property
    def text(self) -> str:
        return "\n".join(self.said)


def test_the_dry_run_needs_no_account_and_leaves_no_trace(tmp_path):
    bench = Bench(at(MON, "17:00"))

    assert bench.run("plan") == 0

    assert "nearest expiries" in bench.text
    assert bench.dhan.asked == []
    assert [p.name for p in (tmp_path / "ohlc").iterdir()] == ["1MIN"]


def test_the_dry_run_takes_a_list_from_disk_and_another_day(tmp_path):
    (tmp_path / "list.csv").write_text(listing(market.dhan_rows(MON)))
    bench = Bench(at(MON, "11:00"))

    assert bench.run("plan", "--list", "list.csv", "--at", "2026-12-29T16:00") == 0

    assert bench.fetched == 0
    assert "Tuesday 29 December 2026" in bench.text


def test_the_dry_run_knows_what_the_job_already_holds(tmp_path, account):
    bench = Bench(at(MON, "16:05"))
    with Store(tmp_path / "ohlc") as store:
        store.save_list(MON, listing(market.dhan_rows(MON)).encode())
        item = next(i for i in store.instruments(MON) if i.kind == "INDEX")
        from app.candles_dhan.client import Ask, Reply

        store.keep(
            Ask.candles(item, MON, MON),
            Reply('{"timestamp": []}'),
            session=MON,
            asked_at=1,
            whole=True,
        )
        # The service may be running: the dry run reads beside it.
        assert bench.run("plan") == 0

    [spots] = [line for line in bench.text.splitlines() if line.startswith("index spots")]
    assert spots.split()[-3] == "3"


def test_the_trial_writes_apart_compares_and_touches_nothing_else(tmp_path, account):
    bench = Bench(at(MON, "16:05"))
    mine = tmp_path / "ohlc" / "1MIN" / "INDEX"
    mine.mkdir()

    assert bench.run("trial") == 0

    into = tmp_path / "ohlc" / "_trial" / "dhan"
    names = {p.parent.parent.name for p in (into / "1MIN" / "CHAIN").rglob("*.zst")}
    assert names == {"NIFTY", "SENSEX", "M_M"}  # IDEA is not among the trial's names
    assert list((into / "1MIN" / "EQUITY").rglob("*.zst"))
    assert list((into / "_state" / "dhan" / "work").rglob("*.zst"))  # every answer is kept
    assert not list(mine.iterdir())
    assert not (tmp_path / "ohlc" / "candles.changed.json").exists()
    assert bench.text.count("nothing to compare") == 3  # the last three sessions


def test_the_whole_trial_asks_as_a_real_night_would(tmp_path, account):
    bench = Bench(at(MON, "16:05"))

    bench.run("trial", "--whole", "--into", str(tmp_path / "apart"))

    names = {p.parent.parent.name for p in (tmp_path / "apart/1MIN/CHAIN").rglob("*.zst")}
    assert "IDEA" in names


def test_the_trial_waits_for_a_moment_that_is_near_and_gives_up_on_one_that_is_not(account):
    bench = Bench(at(MON, "11:00"))

    assert bench.run("trial") == 1

    assert "market's hours" in bench.text
    assert (bench.fetched, bench.dhan.asked) == (0, [])


def test_the_trial_never_writes_into_the_folder_strategyspace_reads(tmp_path, account):
    bench = Bench(at(MON, "16:05"))

    assert bench.run("trial", "--into", str(tmp_path / "ohlc")) == 2

    assert bench.dhan.asked == []


@pytest.mark.parametrize("command", ["trial", "serve"])
def test_without_an_account_nothing_is_asked(command):
    bench = Bench(at(MON, "16:05"))
    bench.tools.stopping = lambda: True

    code = bench.run(command)

    assert code == (2 if command == "trial" else 0)
    assert bench.dhan.asked == []
    assert "DHAN_CLIENT_ID" in bench.text


def test_a_bad_setting_is_named_without_its_value(monkeypatch, account):
    monkeypatch.setenv("DHAN_TOKEN_BROKER_TOTP_SEED", "not base32 SECRET")
    bench = Bench(at(MON, "16:05"))

    assert bench.run("serve") == 2

    assert "DHAN_TOKEN_BROKER_TOTP_SEED" in bench.text
    assert "SECRET" not in bench.text


def test_the_service_refuses_a_folder_that_is_not_the_candles(tmp_path, monkeypatch, account):
    monkeypatch.setenv("DHAN_CANDLES_PATH", str(tmp_path / "empty"))
    bench = Bench(at(MON, "16:05"))

    assert bench.run("serve") == 2

    assert "1MIN" in bench.text
    assert not (tmp_path / "empty").exists()


def test_the_service_runs_an_evening_and_status_tells_it(tmp_path, monkeypatch, account):
    monkeypatch.setenv("DHAN_CANDLES_FROM", str(MON))
    bench = Bench(at(MON, "16:05"))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)

    assert bench.run("serve") == 0
    assert (tmp_path / f"ohlc/1MIN/CHAIN/NSE/IDEA/2026/{MON}.bin.zst").is_file()
    assert (tmp_path / "ohlc/candles.changed.json").is_file()

    bench.said.clear()
    assert bench.run("status") == 0
    assert "Dhan candles for 2026-12-28" in bench.text
    assert f"files from {MON}" in bench.text
    assert "Week of 28 December, to Monday 28" in bench.text
    kept = json.loads((tmp_path / "ohlc/_state/dhan/last-run.json").read_text())
    assert kept["week"]["due"] >= kept["week"]["held"] > 0


def test_the_status_counts_the_week_beside_a_job_that_is_running(tmp_path, account):
    bench = Bench(at(MON, "16:05"))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)
    bench.run("serve")
    bench.said.clear()

    with Store(tmp_path / "ohlc"):  # the running job holds the store
        assert bench.run("status") == 0

    assert bench.text.count("Week of") == 1


def test_status_before_the_first_run_says_so_and_names_what_is_missing():
    bench = Bench(at(MON, "16:05"))

    assert bench.run("status") == 0

    assert "has not run" in bench.text
    assert "DHAN_CANDLES_FROM" in bench.text


def test_the_trial_and_the_service_never_ask_at_the_same_time(tmp_path, account):
    from app.candles_dhan.cli import asking

    bench = Bench(at(MON, "16:05"))
    with asking(tmp_path / "ohlc"):
        assert bench.run("trial") == 2

    assert bench.dhan.asked == []
    assert "already asking" in bench.text


def test_the_trial_says_whose_candles_its_futures_hold(tmp_path, account):
    bench = Bench(at(MON, "16:05"))

    bench.run("trial")
    assert "no expired contract in FYERS' FUTURES files: BSE SENSEX, NSE M&M" in bench.text

    bench.said.clear()
    assert bench.run("futures") == 0
    assert "Not compared" in bench.text


def test_without_a_trial_there_are_no_futures_to_look_at(tmp_path):
    bench = Bench(at(MON, "18:00"))

    assert bench.run("futures") == 2

    assert "holds no trial" in bench.text
    assert not (tmp_path / "ohlc" / "_trial").exists()


def test_compare_reads_the_trial_and_the_real_folder(tmp_path):
    bench = Bench(at(MON, "18:00"))

    assert bench.run("compare", "--day", str(MON)) == 0

    assert "nothing to compare" in bench.text


def test_the_report_file_holds_no_secret(tmp_path, monkeypatch, account):
    bench = Bench(at(MON, "16:05"))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)
    bench.run("serve")

    text = (tmp_path / "ohlc/_state/dhan/last-run.json").read_text() + bench.text
    for secret in (SEED, "cf-secret", "id.access", "1100000001", "T0"):
        assert secret not in text
    assert json.loads((tmp_path / "ohlc/_state/dhan/last-run.json").read_text())["asked"] > 0
    assert datetime.fromtimestamp(bench.clock.now, IST).date() >= date(2026, 12, 28)


def test_in_market_hours_the_dry_run_counts_with_the_jobs_own_list(tmp_path):
    bench = Bench(at(MON, "11:00"))
    with Store(tmp_path / "ohlc") as store:
        store.save_list(MON, listing(market.dhan_rows(MON)).encode())

    assert bench.run("plan") == 0

    assert bench.fetched == 0
    assert f"with the list of {MON}" in bench.text
    assert "nearest expiries" in bench.text


def test_in_market_hours_without_a_list_the_dry_run_says_what_to_do():
    bench = Bench(at(MON, "11:00"))

    assert bench.run("plan") == 2

    assert bench.fetched == 0
    assert "--list" in bench.text


def test_a_special_session_named_in_the_settings_is_a_trading_day(monkeypatch, account):
    monkeypatch.setenv("MARKET_SPECIAL_SESSIONS", "2027-01-31")
    bench = Bench(at("2027-01-31", "11:00"))

    assert bench.run("trial") == 1

    assert (bench.fetched, bench.dhan.asked) == (0, [])


def _enter(path, *days):
    overrides = MarketOverrides()
    for day in days:
        is_holiday = isinstance(day, Holiday)
        overrides = overrides.with_holiday(day) if is_holiday else overrides.with_special(day)
    MarketOverrideStore(path).save(overrides)


def test_the_status_tells_what_it_knows_from_the_dashboard(tmp_path, monkeypatch):
    path = tmp_path / "market_calendar.json"
    monkeypatch.setenv("MARKET_CALENDAR_FILE", str(path))

    def told() -> str:
        bench = Bench(at(MON, "18:00"))
        assert bench.run("status") == 0
        return bench.text

    assert "nothing from the dashboard" in told()

    _enter(path)
    assert "no holiday and no special session from today on" in told()

    past, session = Holiday.create("2026-12-25"), ("2027-01-31", "09:15", "15:30")
    _enter(path, past, Holiday.create("2027-01-26"), SpecialSession.create(*session))
    text = told()
    assert "holiday 2027-01-26, special session 2027-01-31 (09:15 to 15:30)" in text
    assert "2026-12-25" not in text

    path.write_text("{half")
    assert "not valid JSON" in told()


def test_a_holiday_entered_on_the_dashboard_lets_the_job_ask_at_noon(
    tmp_path, monkeypatch, account
):
    path = tmp_path / "market_calendar.json"
    monkeypatch.setenv("MARKET_CALENDAR_FILE", str(path))
    _enter(path, Holiday.create(str(MON)))
    bench = Bench(at(MON, "12:00"))

    bench.run("trial")

    assert bench.fetched == 1
    assert "market's hours" not in bench.text


def test_the_service_follows_the_requests_a_day_from_the_dashboard(tmp_path, monkeypatch, account):
    monkeypatch.setenv("MARKET_CALENDAR_FILE", str(tmp_path / "_calendar/market_calendar.json"))
    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress.json"))
    RequestCap(tmp_path / "_calendar" / "candle_requests.json").save(77_000)
    bench = Bench(at(MON, "16:05"))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)

    assert bench.run("serve") == 0

    told = json.loads((tmp_path / "progress.json").read_text())
    assert told["requests"]["most"] == 77_000
    bench.said.clear()
    assert bench.run("plan") == 0
    assert "77,000 a day" in bench.text


# --- the nightly comparison ---------------------------------------------------------------------


def _after_an_evening(tmp_path) -> Bench:
    """The job has asked for Monday and kept the answers; FYERS has written NIFTY's index."""
    bench = Bench(at(MON, "16:05"))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)
    assert bench.run("serve") == 0
    name = f"1MIN/INDEX/NSE/NIFTY/2026/{MON}.bin.zst"
    path = tmp_path / "ohlc" / name
    path.parent.mkdir(parents=True)
    path.write_bytes(_fyers_tree()[name])
    bench.said.clear()
    return bench


def test_the_service_has_the_nights_compared_beside_it(tmp_path, account):
    bench = _after_an_evening(tmp_path)

    assert bench.watch.told == ["begin", "end"]


def test_the_nightly_command_compares_the_last_session_and_status_tells_of_it(tmp_path, account):
    bench = _after_an_evening(tmp_path)
    bench.clock.now = at(MON, "23:00")
    asked = len(bench.dhan.asked)

    assert bench.run("nightly") == 0

    assert len(bench.dhan.asked) == asked
    assert bench.stepped_back == [True]
    assert "Compared with FYERS: 2026-12-28, look 1" in bench.text
    side = tmp_path / "ohlc" / "_trial" / "dhan-nightly"
    assert (side / f"1MIN/CHAIN/NSE/IDEA/2026/{MON}.bin.zst").is_file()

    bench.said.clear()
    assert bench.run("nightly", "--show") == 0
    assert "**NIFTY**" in bench.text and "every close the same" in bench.text

    bench.said.clear()
    bench.run("status")
    assert "Compared with FYERS: 2026-12-28, look 1" in bench.text


@pytest.mark.parametrize(
    ("argv", "words"),
    [
        (("--day", "2026-12-29"), "not over yet"),
        (("--show",), "no night has been compared"),
        (("--into", "ohlc"), "a folder of its own"),
    ],
)
def test_the_nightly_command_refuses_what_makes_no_sense(tmp_path, argv, words):
    bench = Bench(at(MON, "23:00"))

    assert bench.run("nightly", *argv) == 2

    assert words in bench.text
    assert not list((tmp_path / "ohlc" / "1MIN").iterdir())


def test_a_day_the_job_writes_itself_is_not_compared(monkeypatch):
    monkeypatch.setenv("DHAN_CANDLES_FROM", str(MON))
    bench = Bench(at(MON, "23:00"))

    assert bench.run("nightly") == 2

    assert "job's own" in bench.text


def test_the_real_watch_looks_into_the_side_folder_with_hours_of_its_own(tmp_path, monkeypatch):
    settings = cli._settings()

    watch = cli._watch_the_nights(settings, Bench(at(MON, "16:05")).tools)

    assert watch._into == tmp_path / "ohlc" / "_trial" / "dhan-nightly"
    assert watch._sessions is not settings.sessions
    assert watch._until is None

    monkeypatch.setenv("DHAN_CANDLES_FROM", "2027-01-04")
    watch = cli._watch_the_nights(cli._settings(), Bench(at(MON, "16:05")).tools)
    assert watch._until == date(2027, 1, 4)
