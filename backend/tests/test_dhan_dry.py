"""The dry run: what a session would ask, without a token and without asking."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from dhan_world import IST, future, index, listing, option, stock

from app.candles_dhan.dry import dry_run
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.store import Store

TUE = date(2026, 12, 29)


def _store(root, count=5) -> Store:
    store = Store(root)
    rows = [
        index("NSE", 13, "NIFTY"),
        stock(2885, "RELIANCE"),
        future("NSE", 50, "NIFTY", "2026-12-29"),
        *(option("NSE", 100 + n, "NIFTY", "2027-01-05", 25_000 + n, "CE") for n in range(count)),
        future("MCX", 300, "GOLD", "2026-12-29", kind="FUTCOM", segment="M"),
    ]
    store.save_list(TUE, listing(rows).encode())
    return store


def _at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-29T{clock}:00").replace(tzinfo=IST)


def test_it_lists_the_phases_with_their_requests(tmp_path):
    with _store(tmp_path) as store:
        lines = dry_run(store, Sessions(), _at("16:00")).splitlines()

    assert "Tuesday 29 December 2026" in lines[0]
    found = {line.split("  ")[0].strip(): line.split() for line in lines}
    assert found["expiring today"][-3:] == ["1", "16:00", "16:00"]
    assert found["nearest expiries"][-3] == "5"
    assert found["cash stocks"][-3] == "1"
    assert found["MCX"][-2:] == ["23:56", "23:56"]


def test_in_the_quiet_hours_it_shows_the_coming_evening(tmp_path):
    with _store(tmp_path) as store:
        text = dry_run(store, Sessions(), _at("11:00"))

    assert "from 16:00" in text


def _with_far_expiries(root, count) -> Store:
    store = Store(root)
    far = [
        option("BSE", 1_000 + n, "TCS", "2027-01-28", 100 + n, "CE", kind="OPTSTK")
        for n in range(count)
    ]
    gold = future("MCX", 300, "GOLD", "2026-12-29", kind="FUTCOM", segment="M")
    store.save_list(TUE, listing([index("NSE", 13, "NIFTY"), gold, *far]).encode())
    return store


def test_the_rest_goes_around_mcx_and_stops_at_the_markets_hours(tmp_path):
    with _with_far_expiries(tmp_path, 1_000) as store:
        text = dry_run(store, Sessions(), _at("16:00"), per_day=600)

    lines = [line.split() for line in text.splitlines() if line.startswith("all other")]
    assert [line[-3] for line in lines] == ["598", "0"][: len(lines)]
    # NIFTY and MCX's future take two of the day's 600.
    assert "402 more wait for the next nights" in text


def test_after_midnight_the_rest_leaves_the_evening_its_share(tmp_path):
    with _with_far_expiries(tmp_path, 3_000) as store:
        text = dry_run(store, Sessions(), _at("23:50"), per_day=64_400)

    [before, after] = [line.split() for line in text.splitlines() if line.startswith("all other")]
    assert before[-2:] == ["23:50", "23:56"]
    assert int(before[-3]) == pytest.approx(6 * 60 * 2.5, abs=10)
    # Four minutes to midnight, and then 100: all that Wednesday's night can spare, for its
    # morning has a share as well.
    assert int(after[-3]) == pytest.approx(4 * 60 * 2.5 + 100, abs=10)


def test_in_the_small_hours_mcx_is_due_at_once_and_the_night_ends_at_six(tmp_path):
    with _with_far_expiries(tmp_path, 3_000) as store:
        text = dry_run(store, Sessions(), datetime(2026, 12, 30, 0, 30, tzinfo=IST), per_day=64_400)

    rows = {line[:40].strip(): line.split()[-3:] for line in text.splitlines()}
    assert rows["MCX"] == ["1", "00:30", "00:30"]
    assert rows["all other expiries"][-1] == "06:00"
    assert text.count("all other expiries") == 2  # its row, and its first titles


def test_what_was_asked_today_counts(tmp_path):
    with _with_far_expiries(tmp_path, 1_000) as store:
        store.count_requests(TUE, 500)
        text = dry_run(store, Sessions(), _at("16:00"), per_day=600)

    assert "902 more wait" in text


def test_it_changes_nothing(tmp_path):
    with _store(tmp_path) as store:
        before = store.held_all()
        dry_run(store, Sessions(), _at("16:00"))
        assert store.held_all() == before
        assert store.requests(TUE) == 0


def test_the_morning_after_the_token_has_its_own_share(tmp_path):
    morning = datetime(2026, 12, 30, 8, 31, 37, tzinfo=IST)
    with _with_far_expiries(tmp_path, 6_000) as store:
        store.count_requests(date(2026, 12, 30), 15_700)
        text = dry_run(store, Sessions(), morning)

    [row] = [line.split() for line in text.splitlines() if line.startswith("all other expiries ")]
    assert row[-2:] == ["08:31", "08:59"]
    # All of the 27 minutes and a half, which is less than the 4,300 that are kept for them.
    assert int(row[-3].replace(",", "")) == pytest.approx(1_643 * 2.5, abs=5)
