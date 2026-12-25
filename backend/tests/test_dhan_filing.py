"""The files are the only copy: every contract is in one, and nothing goes unread."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta

import dhan_tree as market
import pytest
from dhan_world import at, listing
from test_dhan_build import (
    MON,
    TUE,
    WED,
    Evenings,
    _fails,
    _fyers_tree,
    _tree,
    without_disk_syncs,
)

from app.candles_dhan import build, shelf
from app.candles_dhan.book import Book
from app.candles_dhan.client import Ask, Reply
from app.candles_dhan.dayfile import CandleHeader, candles_file, read_candles_file
from app.candles_dhan.filing import Filing
from app.candles_dhan.ist import ist_day
from app.candles_dhan.store import Store


@pytest.fixture(autouse=True)
def _no_disk_syncs(monkeypatch):
    without_disk_syncs(monkeypatch)


@pytest.fixture
def evenings(tmp_path):
    made = []

    def make(**changes):
        made.append(Evenings(tmp_path, **changes))
        return made[-1]

    yield make
    for one in made:
        one.close()


def _wide(root, line, day) -> dict[str, list]:
    path = root / f"1MIN/FNO/{line}/{day:%Y}/{day}.bin.zst"
    header, rows = read_candles_file(path.read_bytes())
    return {i.symbol: found.tolist() for i, found in zip(header.instruments, rows, strict=True)}


def _work(root) -> list[str]:
    return [p.name for p in (root / "_state/dhan/work").rglob("*") if p.is_file()]


def test_every_contract_is_in_its_underlyings_file_once_the_week_is_finished(evenings, tmp_path):
    job = evenings(source="dhan")
    for day in market.DAYS:
        job.on(day)

    for item in market.contracts():
        line = f"{item.exchange}/{item.name.replace('&', '_')}"
        for day in market.DAYS:
            truth = [
                r[0] for r in market.candles(item) if at(day, "00:00") <= r[0] < at(day, "23:59")
            ]
            held = _wide(tmp_path, line, day).get(item.fyers, []) if truth else []
            assert [row[0] for row in held] == truth, (item.fyers, day)


def test_later_contracts_join_a_file_and_nothing_in_it_is_lost(evenings, tmp_path):
    job = evenings(source="dhan")
    job.on(MON)
    job.on(TUE)
    before = _wide(tmp_path, "NSE/IDEA", TUE)
    assert not any("27JAN" in symbol for symbol in before)

    job.on(WED)

    after = _wide(tmp_path, "NSE/IDEA", TUE)
    assert any("27JAN" in symbol for symbol in after)
    assert {symbol: after[symbol] for symbol in before} == before


def test_a_later_answer_that_lacks_a_minute_does_not_take_it_from_the_file(evenings, tmp_path):
    job = evenings(source="dhan")
    key = ("NSE_FNO", next(i.security for i in market.contracts() if i.fyers.endswith("JANFUT")))
    whole = job.dhan.candles[key]
    job.on(MON)
    before = _wide(tmp_path, "NSE/NIFTY", MON)["NSE:NIFTY27JANFUT"]

    # On Tuesday Dhan gives Monday again, without its 12:00 and with another 09:15.
    changed = [[r[0], 1.0, 1.0, 1.0, 1.0, 1, 1] if r[0] == at(MON, "09:15") else r for r in whole]
    job.dhan.candles[key] = [r for r in changed if r[0] != at(MON, "12:00")]
    job.on(TUE)

    after = _wide(tmp_path, "NSE/NIFTY", MON)["NSE:NIFTY27JANFUT"]
    assert [row[0] for row in after] == [row[0] for row in before]
    assert after[0][2:6] == (100, 100, 100, 100)
    assert after[1:] == before[1:]


def test_a_wide_file_of_fyers_is_left_as_it_is(evenings, tmp_path):
    name = f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst"
    theirs = _fyers_tree()[name]
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(theirs)

    evenings(source="dhan").on(MON)

    assert (tmp_path / name).read_bytes() == theirs
    assert _work(tmp_path) == []


def test_after_a_run_no_answer_is_left_and_the_next_evening_still_goes_on(evenings, tmp_path):
    job = evenings()

    for day in market.DAYS:
        job.on(day)
        assert _work(tmp_path) == [], day

    assert _tree(tmp_path) == _fyers_tree()


def test_without_a_first_day_nothing_is_removed(evenings, tmp_path):
    evenings(since=None).on(MON)

    assert sorted(_work(tmp_path)) == [
        "BSE_FNO.jsonl.zst",
        "IDX_I.jsonl.zst",
        "NSE_EQ.jsonl.zst",
        "NSE_FNO.jsonl.zst",
    ]


def test_the_trial_keeps_every_answer(evenings, tmp_path):
    evenings(keep=True).on(MON)

    assert len(_work(tmp_path)) == 4
    assert (tmp_path / f"1MIN/FNO/NSE/IDEA/2026/{MON}.bin.zst").is_file()


def test_answers_a_file_still_waits_for_are_kept_until_it_is_written(evenings, tmp_path):
    job = evenings()
    _fails(job, 2031)  # M&M's cash holds up the whole EQUITY file
    job.on(MON)
    assert _work(tmp_path) == ["NSE_EQ.jsonl.zst"]

    job.interfere = lambda ask: None
    job.on(TUE)

    assert _work(tmp_path) == []
    name = f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst"
    assert _tree(tmp_path)[name] == _fyers_tree()[name]


@pytest.mark.parametrize("price", [31.001, None])
def test_an_answer_with_an_odd_candle_is_kept_and_said(evenings, tmp_path, price):
    job = evenings()
    row = job.dhan.candles[("NSE_FNO", 40_001)][-1]
    job.dhan.candles[("NSE_FNO", 40_001)][-1] = [row[0], price, *row[2:]]

    report = job.on(MON) if row[0] < at(TUE, "00:00") else job.on(market.DAYS[1])

    assert "NSE_FNO.jsonl.zst" in _work(tmp_path)
    assert any("odd" in note for note in report.notes)


def test_an_answer_that_cannot_be_read_is_kept(evenings, tmp_path):
    job = evenings()
    text = json.dumps({"timestamp": "new format"})
    job.interfere = lambda ask: Reply(text) if ask.instrument.security_id == 14366 else None

    job.on(MON)

    assert "NSE_EQ.jsonl.zst" in _work(tmp_path)


def test_an_answer_whose_file_does_not_read_back_equal_is_kept(evenings, tmp_path, monkeypatch):
    real = build.candles_file

    def loses_a_candle(header, rows):
        if header.segment == "FNO" and header.name == "IDEA":
            rows = [rows[0][:-1], *rows[1:]]
        return real(header, rows)

    monkeypatch.setattr(build, "candles_file", loses_a_candle)
    job = evenings(source="dhan")

    report = job.on(MON)

    assert _work(tmp_path) == ["NSE_FNO.jsonl.zst"]
    assert any("IDEA" in note for note in report.notes)


def test_a_second_run_the_same_evening_finds_nifty_in_its_file(evenings):
    job = evenings()
    job.on(MON)
    asked = len(job.dhan.asked)

    report = job.on(MON, "18:00")

    assert report.stopped is None
    assert len(job.dhan.asked) == asked


def test_mcx_has_its_wide_file_and_its_futures_and_a_day_of_its_own(evenings, tmp_path):
    from dhan_world import future, option

    job = evenings(source="dhan")
    rows = market.dhan_rows
    gold = [
        future("MCX", 900, "GOLD", "2027-02-05", kind="FUTCOM", segment="M"),
        option("MCX", 901, "GOLD", "2027-01-29", 98_500, "CE", kind="OPTFUT", segment="M"),
    ]
    from dhan_world import listing

    job.run._fetch_list = lambda: listing([*rows(job.today), *gold]).encode()
    night = [(at(MON, clock), *[98_000.0] * 4, 5, 70) for clock in ("09:00", "17:30", "23:54")]
    job.dhan.candles |= {("MCX_COMM", 900): night, ("MCX_COMM", 901): night[1:]}

    job.on(MON)
    assert not (tmp_path / "1MIN/FNO/MCX").exists()
    job.on(MON, "23:57")

    wide = _wide(tmp_path, "MCX/GOLD", MON)
    assert {symbol: len(rows) for symbol, rows in wide.items()} == {
        "MCX:GOLD27FEBFUT": 3,
        "MCX:GOLD27JAN98500CE": 2,
    }
    path = tmp_path / f"1MIN/FUTURES/MCX/GOLD/2026/{MON}.bin.zst"
    header, _ = read_candles_file(path.read_bytes())
    assert [i.symbol for i in header.instruments] == ["MCX:GOLD27FEBFUT"]
    assert _work(tmp_path) == []


# --- candles of a live future that FYERS' files leave out ---------------------------------


def _fyers_wide_without(tmp_path, *symbols):
    """FYERS' wide file of NIFTY for the day before the first, as ``fno`` writes it: of a live
    future it takes only the days after the last expiry."""
    path = tmp_path / f"1MIN/FNO/NSE/NIFTY/2026/{market.BEFORE}.bin.zst"
    header, rows = read_candles_file(path.read_bytes())
    held = [
        (i, r) for i, r in zip(header.instruments, rows, strict=True) if i.symbol not in symbols
    ]
    names = tuple(i for i, _ in held)
    path.write_bytes(candles_file(replace(header, instruments=names), [r for _, r in held]))
    return path


def test_a_futures_candles_that_fyers_left_out_are_kept_and_named(evenings, tmp_path):
    job = evenings(source="dhan")
    path = _fyers_wide_without(tmp_path, "NSE:NIFTY27JANFUT", "NSE:NIFTY27FEBFUT")
    before = path.read_bytes()

    report = job.on(MON)

    # In the invented market that file holds another day's minutes, so nothing joins it.
    assert path.read_bytes() == before
    assert _work(tmp_path) == ["NSE_FNO.jsonl.zst"]
    [note] = [n for n in report.notes if "leave out" in n]
    assert "2 futures" in note and str(market.BEFORE) in note
    [january] = [
        i
        for i in job.store.instruments(MON)
        if i.name == "NIFTY" and i.is_future and i.expiry == date(2027, 1, 25)
    ]
    assert len(job.store.rows(january, market.BEFORE, market.BEFORE)) > 0


def test_an_option_fyers_file_does_not_hold_is_named_but_holds_nothing_up(evenings, tmp_path):
    job = evenings(source="dhan")
    path = _fyers_wide_without(tmp_path, "NSE:NIFTY26DEC25050CE")
    assert path.is_file()

    report = job.on(MON)

    assert _work(tmp_path) == []
    assert any("options or stocks that Dhan has candles of" in note for note in report.notes)


def test_what_fyers_left_out_is_kept_once_and_never_called_lost(evenings, tmp_path):
    """A future that does not trade gives its last old day again every evening."""
    job = evenings(source="dhan")
    _fyers_wide_without(tmp_path, "NSE:NIFTY27FEBFUT")
    [february] = [i for i in market.contracts() if i.fyers == "NSE:NIFTY27FEBFUT"]
    old = [r for r in market.candles(february) if r[0] < at(MON, "00:00")]
    job.dhan.candles[("NSE_FNO", february.security)] = old

    for day in (MON, TUE, WED):
        report = job.on(day)
    assert [p.parent.name for p in (tmp_path / "_state/dhan/work").rglob("*.zst")] == [str(MON)]

    job.builder.settle(WED + timedelta(days=30), WED)
    # A month later it still waits: its day may yet be added to FYERS' file.
    assert not (tmp_path / "_state/dhan/aside").exists()
    assert [p.parent.name for p in (tmp_path / "_state/dhan/work").rglob("*.zst")] == [str(MON)]
    assert job.store.lost(MON) == [] and report.lost == []


def test_every_contract_that_fyers_files_lack_is_written_down(evenings, tmp_path):
    job = evenings(source="dhan")
    traded = {market.BEFORE, MON}
    symbol = next(
        i.fyers
        for i in market.contracts()
        if i.kind == "option"
        and i.name == "NIFTY"
        and traded <= {ist_day(row[0]) for row in market.candles(i)}
    )
    _fyers_wide_without(tmp_path, symbol)

    report = job.on(MON)

    [note] = [n for n in report.notes if "options or stocks" in n]
    assert "not-in-fyers-files.json" in note
    kept = json.loads((tmp_path / "_state/dhan/not-in-fyers-files.json").read_text())
    assert kept[symbol] == [str(market.BEFORE)]
    assert len(kept) > 8


def test_a_file_of_our_own_from_before_the_first_day_is_checked_minute_by_minute(tmp_path):
    """The operator moved DHAN_CANDLES_FROM to a later day, and Dhan corrects an earlier one."""
    first = Evenings(tmp_path, source="dhan")
    first.on(MON)
    first.close()
    job = Evenings(tmp_path, source="dhan", since=WED)
    [january] = [i for i in market.contracts() if i.fyers == "NSE:NIFTY27JANFUT"]
    late = [at(MON, "12:30"), *[25_000.0] * 4, 5, 70]
    job.dhan.candles[("NSE_FNO", january.security)] = sorted([*market.candles(january), late])
    try:
        report = job.on(TUE)

        assert _work(tmp_path) != []
        assert any("does not hold 1 answered" in note for note in report.notes)
    finally:
        job.close()


def test_the_fallbacks_candles_are_filed_before_its_answers_go(tmp_path):
    from test_dhan_rolling import Dropped

    job = Dropped(tmp_path)
    try:
        job.on(MON)
        job.on(TUE)
        wide = _wide(tmp_path, "NSE/NIFTY", TUE)
        expiring = [symbol for symbol in wide if "26DEC" in symbol and "FUT" not in symbol]
        assert 30 <= len(expiring) < 60  # of 242 contracts: those near the money
        assert _work(tmp_path) == []
    finally:
        job.close()


def test_a_week_away_from_the_market_costs_only_what_expired(evenings, tmp_path):
    """No run on Tuesday: NIFTY's expiry of that day is lost, everything else is whole."""
    job = evenings()
    job.on(MON)
    job.on(WED)

    ours, theirs = _tree(tmp_path), _fyers_tree()
    different = {path for path in theirs if ours.get(path) != theirs[path]}
    assert all(str(TUE) in path for path in different)
    assert f"1MIN/EQUITY/NSE/2026/{TUE}.bin.zst" not in different
    assert f"1MIN/CHAIN/BSE/SENSEX/2026/{TUE}.bin.zst" not in different
    assert date(2026, 12, 29) == TUE


# --- the cost of the check ---------------------------------------------------------------


@pytest.mark.parametrize("since", [date(2027, 1, 25), date(2026, 12, 28)])
def test_each_file_is_opened_a_few_times_however_many_instruments_are_checked(
    tmp_path, monkeypatch, since
):
    """The first evening brings weeks of days for every contract: opening a day's file again
    for each of them would take hours."""
    from dhan_world import answer, index, option, stock

    last = date(2027, 1, 25)
    days = [d for n in range(28, 0, -1) if (d := last - timedelta(days=n)).weekday() < 5]
    rows = [index("NSE", 13, "NIFTY"), *(stock(100 + n, f"S{n}") for n in range(12))]
    rows += [option("NSE", 500 + n, "NIFTY", str(last), 20_000 + n, "CE") for n in range(12)]
    candles = [(at(day, "10:00"), 1.0, 1.0, 1.0, 1.0, 1, 1) for day in days]
    opened = []
    real = shelf.read_candles_file
    with Store(tmp_path) as store:
        store.save_list(last, listing(rows).encode())
        place = shelf.Shelf(tmp_path)
        book = Book(store, place)
        items = [i for i in store.instruments(last) if i.kind != "INDEX"]
        for item in items:
            ask = Ask.candles(item, days[0], last)
            reply = Reply(json.dumps(answer(candles)))
            store.keep(ask, reply, session=last, asked_at=1, whole=True)
        wrote = "fyers" if since > days[-1] else "dhan"
        for day in days:
            for folder, name in (("EQUITY", ""), ("FNO", "NIFTY")):
                held = [
                    (book.entry(i), book.answered(i, day))
                    for i in items
                    if bool(i.expiry) == bool(name)
                ]
                entries = tuple(entry for entry, _ in held)
                header = CandleHeader(f"{day}", folder, "NSE", name, wrote, entries)
                place.put(
                    place.path(folder, "NSE", name, day), candles_file(header, [r for _, r in held])
                )
        monkeypatch.setattr(shelf, "read_candles_file", lambda data: opened.append(1) or real(data))
        filing = Filing(store, place, book, since, candles_file)
        filing.clear(last)

        assert (filing.notes, store.packs()) == ([], [])
    assert len(opened) <= 2 * 2 * len(days)
