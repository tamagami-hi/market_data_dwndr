"""The days a live future lacks: asked every evening, and only what is new is kept."""

from __future__ import annotations

import json
from datetime import date, timedelta

import dhan_tree as market
import pytest
from dhan_world import answer, at, future, index
from test_dhan_build import MON, TUE, WED, Evenings, without_disk_syncs
from test_dhan_run import Bench, _rows

from app.candles_dhan.client import Ask, Reply, ServerTrouble
from app.candles_dhan.dayfile import read_candles_file
from app.candles_dhan.gaps import MOST_SPANS, jobs_for, lacking, live_futures
from app.candles_dhan.order import WINDOW_DAYS, Phase
from app.candles_dhan.store import Store

JAN = "NSE:NIFTY27JANFUT"
NAMED = "_state/dhan/futures-not-in-files.json"


@pytest.fixture(autouse=True)
def _no_disk_syncs(monkeypatch):
    without_disk_syncs(monkeypatch)


@pytest.fixture
def evenings(tmp_path):
    made = []

    def make(**changes):
        made.append(Evenings(tmp_path, **{"source": "dhan", "since": None, **changes}))
        return made[-1]

    yield make
    for one in made:
        one.close()


def _key(symbol: str) -> tuple[str, int]:
    return "NSE_FNO", next(i.security for i in market.contracts() if i.fyers == symbol)


def _asked(job, symbol: str, since: int = 0) -> list[tuple[date, date]]:
    of = _key(symbol)
    asks = [
        a for a in job.dhan.asked[since:] if (a.instrument.segment, a.instrument.security_id) == of
    ]
    return [(a.first, a.last) for a in asks]


def _silent_on(job, symbol: str, *days: date) -> list:
    """Dhan does not have these days of the contract yet. Returns all it would have."""
    whole = job.dhan.candles[_key(symbol)]
    job.dhan.candles[_key(symbol)] = [
        r for r in whole if not any(at(d, "00:00") <= r[0] <= at(d, "23:59") for d in days)
    ]
    return whole


def test_a_day_dhan_did_not_give_is_asked_every_evening_until_it_comes(evenings, tmp_path):
    job = evenings()
    whole = _silent_on(job, JAN, MON)
    job.on(MON)
    assert _asked(job, JAN)[1:] == []  # what was asked this evening is not asked twice

    before = len(job.dhan.asked)
    job.on(TUE)
    assert (MON, MON) in _asked(job, JAN, before)
    named = json.loads((tmp_path / NAMED).read_text())["not_given"]
    assert named[JAN] == [str(MON)]
    assert any("has not given" in text for text in job.said)

    job.dhan.candles[_key(JAN)] = whole
    job.on(WED)

    assert JAN not in json.loads((tmp_path / NAMED).read_text())["not_given"]
    item = next(i for i in job.store.instruments(WED) if (i.segment, i.security_id) == _key(JAN))
    assert len(job.store.rows(item, MON, MON)) == 7


def test_it_is_asked_once_an_evening_however_often_the_run_begins(evenings):
    job = evenings()
    _silent_on(job, JAN, MON)
    job.on(MON)
    job.on(TUE)
    before = len(job.dhan.asked)

    job.on(TUE, "20:00")

    assert (MON, MON) not in _asked(job, JAN, before)


def test_an_answer_that_brings_nothing_is_not_kept(evenings):
    job = evenings()
    _silent_on(job, JAN, MON)
    job.on(MON)
    job.on(TUE)

    kept = job.store._db.execute(
        "SELECT first, last FROM answer WHERE segment = ? AND security = ?", _key(JAN)
    ).fetchall()

    assert (str(MON), str(MON)) not in kept
    assert len(kept) == 2  # Monday's evening and Tuesday's


def test_a_day_that_comes_late_joins_the_jobs_own_files(evenings, tmp_path):
    job = evenings(since=MON)
    whole = _silent_on(job, JAN, MON)
    job.on(MON)
    job.dhan.candles[_key(JAN)] = [
        r for r in whole if r[0] < at(MON, "00:00") or r[0] > at(TUE, "00:00")
    ]
    job.on(TUE)
    job.dhan.candles[_key(JAN)] = whole
    job.on(WED)

    for folder in ("FUTURES", "FNO"):
        path = tmp_path / f"1MIN/{folder}/NSE/NIFTY/2026/{MON}.bin.zst"
        header, rows = read_candles_file(path.read_bytes())
        place = [e.symbol for e in header.instruments].index(JAN)
        assert len(rows[place]) == 7, folder
        assert header.source == "dhan"


def test_what_a_contract_still_lacks_when_it_expires_stays_named(evenings, tmp_path):
    job = evenings()
    december = "NSE:NIFTY26DECFUT"
    _silent_on(job, december, MON)
    job.on(MON)
    job.on(TUE)  # its last day
    job.on(WED)

    named = json.loads((tmp_path / NAMED).read_text())
    assert named["never_given"] == {december: [str(MON)]}
    assert december not in named["not_given"]


def test_a_question_that_fails_holds_nothing_up(evenings):
    job = evenings()
    _silent_on(job, JAN, MON)
    job.on(MON)

    def fails(ask):
        if (ask.first, ask.last) == (MON, MON):
            raise ServerTrouble("HTTP 500")

    job.interfere = fails
    report = job.on(TUE)

    assert report.stopped is None and report.failed == []
    assert job.store.failed() == set()


# --- further back, on MCX ---------------------------------------------------------------------

GOLD = future("MCX", 300, "GOLD", "2027-02-05", kind="FUTCOM", segment="M")


def _gold(root, *days: date) -> Bench:
    bench = Bench(root)
    bench.list_rows = [index("NSE", 13, "NIFTY"), index("NSE", 21, "INDIA VIX"), GOLD]
    bench.dhan.candles["MCX_COMM", 300] = [r for day in days for r in _rows(day, 98_000.0)]
    return bench


def test_a_future_of_mcx_is_asked_back_to_its_listing_once(tmp_path):
    old = TUE - timedelta(days=150)
    bench = _gold(tmp_path, old, MON)

    bench.run.once()  # MCX comes last, so its first evening ends with the first window
    [first] = [(a.first, a.last) for a in bench.dhan.asked if a.instrument.security_id == 300]
    bench.clock.now = at(WED, "16:05")
    bench.dhan.candles["IDX_I", 13] += _rows(WED, 25_500.0)
    before = len(bench.dhan.asked)
    bench.run.once()

    asked = [(a.first, a.last) for a in bench.dhan.asked if a.instrument.security_id == 300]
    back = [span for span in asked if span[1] < first[0]]
    assert [last - first for first, last in back] == [timedelta(days=WINDOW_DAYS - 1)] * 2
    assert back[0][1] == first[0] - timedelta(days=1)
    assert back[0][0] <= old  # and the second is empty: nothing further back is asked
    [item] = [i for i in bench.store.instruments(TUE) if i.name == "GOLD"]
    assert len(bench.store.rows(item, old, old)) == 2

    bench.clock.now = at("2026-12-31", "16:05")
    bench.dhan.candles["IDX_I", 13] += _rows("2026-12-31", 25_600.0)
    before = len(bench.dhan.asked)
    bench.run.once()
    again = [a for a in bench.dhan.asked[before:] if a.instrument.security_id == 300]
    assert again and all(a.first >= first[0] for a in again)
    bench.store.close()


def test_a_window_further_back_that_fails_is_left_for_the_next_evening(tmp_path):
    bench = _gold(tmp_path, TUE - timedelta(days=150), MON)
    bench.run.once()
    first = min(a.first for a in bench.dhan.asked if a.instrument.security_id == 300)

    def fails(ask, token):
        if ask.instrument.security_id == 300 and ask.last < first:
            raise ServerTrouble("a code nobody knows")

    bench.dhan.before = fails
    bench.clock.now = at(WED, "16:05")
    bench.dhan.candles["IDX_I", 13] += _rows(WED, 25_500.0)
    before = len(bench.dhan.asked)
    report = bench.run.once()

    back = [a for a in bench.dhan.asked[before:] if a.last < first]
    assert len(back) == 4  # one question and its three tries
    assert report.stopped is None
    bench.store.close()


def test_a_fault_in_the_asking_stops_nothing_else(tmp_path, monkeypatch):
    bench = _gold(tmp_path, MON)

    def fails(*_):
        raise PermissionError("a folder nobody may look into")

    monkeypatch.setattr("app.candles_dhan.gaps.lacking", fails)
    report = bench.run.once()

    assert report.stopped is None
    assert any("could not be added (PermissionError" in note for note in report.notes)
    assert 300 in bench.dhan.ids()  # MCX comes after it
    bench.store.close()


def test_a_contract_that_joined_the_lists_later_lacks_nothing_before(tmp_path):
    bench = _gold(tmp_path, MON)
    old = [r for day in (MON, TUE) for r in _rows(day, 100.0)]
    bench.list_rows.append(future("NSE", 50, "NIFTY", "2027-01-25"))
    bench.dhan.candles["NSE_FNO", 50] = old
    bench.run.once()
    bench.list_rows.append(future("NSE", 60, "NEWCOMER", "2027-01-25", kind="FUTSTK"))
    for day, price in ((WED, 25_500.0), (date(2026, 12, 31), 25_600.0)):
        bench.dhan.candles["IDX_I", 13] += _rows(day, price)
        bench.dhan.candles["NSE_FNO", 50] = old = [*old, *_rows(day, 100.0)]
        bench.clock.now = at(day, "16:05")
        bench.run.once()
    store = bench.store
    futures = live_futures(store, date(2026, 12, 31), WED)

    found = {item.name: days for item, days in lacking(store, futures).items()}

    assert found == {"NEWCOMER": [WED]}
    store.close()


def test_an_older_day_does_not_hide_that_tonights_question_failed(tmp_path):
    bench = _gold(tmp_path, MON)
    bench.run.once()
    store = bench.store
    [item] = [i for i in store.instruments(TUE) if i.name == "GOLD"]
    store.note_failure(item, TUE)

    store.keep(
        Ask.candles(item, MON, MON),
        Reply(json.dumps(answer(_rows(MON, 98_000.0)))),
        session=TUE,
        asked_at=1,
        whole=True,
    )

    assert store.failures(item) == 1
    store.close()


def test_days_whose_answers_vanished_do_not_stop_the_day_files(tmp_path):
    bench = _gold(tmp_path, MON)
    bench.run.once()
    db = bench.store._db
    with db:
        db.execute("INSERT INTO changed VALUES ('MCX_COMM', 300, '2027-02-05', '2026-12-28')")
    bench.store.close()
    for pack in (tmp_path / "_state/dhan/work").rglob("MCX_COMM*"):
        pack.unlink()

    with Store(tmp_path) as store:
        assert store.changed() == []


def test_many_scattered_days_are_one_question(tmp_path):
    days = [MON - timedelta(days=n) for n in range(1, 13)]
    bench = _gold(tmp_path, *days[::2])
    bench.list_rows.append(future("MCX", 301, "GOLD", "2027-04-05", kind="FUTCOM", segment="M"))
    bench.dhan.candles["MCX_COMM", 301] = [r for day in days for r in _rows(day, 99_000.0)]
    bench.run.once()
    store = bench.store
    [item] = [i for i in store.instruments(TUE) if i.security_id == 300]

    found = lacking(store, live_futures(store, TUE, MON))

    assert found[item] == sorted(day for day in days[1::2] if day > min(days[::2]))
    assert len(found[item]) > MOST_SPANS
    [job] = [job for job in jobs_for(store, found) if job.item == item]
    assert [(a.first, a.last) for a in job.asks] == [(found[item][0], found[item][-1])]
    store.close()


def test_a_store_from_before_learns_from_the_answers_it_has(tmp_path):
    bench = _gold(tmp_path, MON)
    bench.run.once()
    db = bench.store._db
    with db:
        db.execute("DELETE FROM given")
        db.execute("DELETE FROM reach")
    db.execute("PRAGMA user_version = 0")
    bench.store.close()

    with Store(tmp_path) as store:
        store.learn_given()
        [item] = [i for i in store.instruments(TUE) if i.name == "GOLD"]
        key = (item.segment, item.security_id, "2027-02-05")
        assert store.given(key) == {MON}
        assert store.reached(key) is not None


def test_a_small_trial_does_not_ask_for_them(tmp_path):
    bench = _gold(tmp_path, MON)
    bench.run._only = lambda work: None if work.phase is Phase.GAPS else work

    bench.run.once()

    assert Phase.GAPS not in bench.run.report.phases
    bench.store.close()
