"""Whether a week is complete: counted from what was listed and what is held."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from dhan_world import IST, FakeKeeper, answer, at, future, index, listing, option, stock
from test_dhan_run import MON, TUE, WED, Bench

from app.candles_dhan.client import Ask, Reply
from app.candles_dhan.pace import Pace
from app.candles_dhan.run import Run
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.store import Store
from app.candles_dhan.week import as_json, last_weeks, text_of, week_of

THU, FRI = date(2026, 12, 31), date(2027, 1, 1)
SESSIONS = Sessions(frozenset({date(2026, 12, 25)}))
ROWS = [
    index("NSE", 13, "NIFTY"),
    index("NSE", 99, "AN INDEX WITHOUT A SPELLING"),
    stock(2885, "RELIANCE"),
    future("NSE", 50, "NIFTY", str(TUE)),
    option("NSE", 101, "NIFTY", str(TUE), 25_000, "CE"),
    option("NSE", 102, "NIFTY", str(TUE), 25_100, "CE"),
    option("NSE", 200, "NIFTY", "2027-01-05", 25_000, "CE", flag="W"),
    option("BSE", 400, "SENSEX", "2027-02-25", 82_000, "PE"),
    future("MCX", 300, "GOLD", "2027-02-05", kind="FUTCOM", segment="M"),
]


def _now(day: date, clock: str) -> datetime:
    return datetime.fromtimestamp(at(day, clock), IST)


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path) as opened:
        for day in (MON, TUE, WED, THU, FRI):
            expired = [r for r in ROWS if "2026" in r["SM_EXPIRY_DATE"] and day > TUE]
            opened.save_list(day, listing([r for r in ROWS if r not in expired]).encode())
        yield opened


def _item(store, security):
    return next(i for i in store.instruments(TUE) if i.security_id == security)


def _hold(store, *securities, to=FRI):
    for security in securities:
        item = _item(store, security)
        last = min(to, item.expiry) if item.expiry else to
        rows = [(at(last, "10:00"), 1.0, 1.0, 1.0, 1.0, 1, 1)]
        ask, reply = Ask.candles(item, MON, last), Reply(json.dumps(answer(rows)))
        store.keep(ask, reply, session=last, asked_at=1, whole=True)


EVERY = (13, 2885, 50, 101, 102, 200, 400, 300)


def test_a_week_with_everything_held_is_complete(store):
    _hold(store, *EVERY)

    week = week_of(store, SESSIONS, _now(FRI, "23:57"))

    assert (week.monday, week.through, week.mcx_through) == (MON, FRI, FRI)
    assert (week.due, week.held, week.missing) == (8, 8, {})
    assert week.is_complete
    assert "COMPLETE" in text_of(as_json(week))


def test_what_is_missing_is_counted_by_reason_and_kind(store):
    _hold(store, 13, 101)
    _hold(store, 200, 2885, to=WED)
    store.note_failure(_item(store, 2885), FRI)

    week = week_of(store, SESSIONS, _now(FRI, "17:00"))

    assert (week.due, week.held) == (8, 2)
    assert week.missing == {
        "not asked yet": {"NSE options": 1, "BSE options": 1, "MCX futures": 1},
        "did not answer": {"NSE shares": 1},
        "expired, asked for once more": {"NSE futures": 1, "NSE options": 1},
    }
    assert not week.is_complete
    text = text_of(as_json(week))
    assert "Not complete" in text
    assert "3 January" in text  # until when the job has time
    assert "did not answer: 1 NSE shares" in text


def test_mcx_is_due_only_to_the_day_it_is_done_with(store):
    _hold(store, *EVERY[:-1])
    _hold(store, 300, to=THU)

    assert week_of(store, SESSIONS, _now(FRI, "17:00")).is_complete
    assert not week_of(store, SESSIONS, _now(FRI, "23:57")).is_complete


def test_what_expired_in_the_week_and_is_gone_ends_it_but_is_never_called_complete(store):
    _hold(store, 13, 2885, 50, 101, 200, 400, 300)
    for day in (WED, THU, FRI):
        store.note_failure(_item(store, 102), day)

    week = week_of(store, SESSIONS, _now(FRI, "23:57"))

    assert week.missing == {"expired and gone": {"NSE options": 1}}
    assert not week.is_complete
    assert week.is_finished
    assert "Finished, but not whole" in text_of(as_json(week))


def test_an_expiry_that_came_by_distance_from_the_money_is_told_apart(store):
    _hold(store, 13, 2885, 50, 200, 400, 300)
    call = _item(store, 101)
    store.note_unserved(call)
    [one] = store.unserved()
    store.settle_unserved(one, rescued=True, near=[call])

    week = week_of(store, SESSIONS, _now(FRI, "23:57"))

    assert (week.held, week.near_the_money) == (6, 1)
    # The strike further out is not in what came by distance.
    assert week.missing == {"expired, asked for once more": {"NSE options": 1}}
    assert not week.is_complete
    assert "only near the money: 1" in text_of(as_json(week))


def test_files_that_wait_for_an_answer_keep_a_week_open(store):
    _hold(store, *EVERY)

    week = week_of(store, SESSIONS, _now(FRI, "23:57"), waiting=["CHAIN NSE IDEA: 1 missing"])

    assert not week.is_complete
    assert "files that wait for an answer: 1" in text_of(as_json(week))


def test_what_expires_next_should_be_held_to_the_day_before(store):
    _hold(store, *EVERY)
    assert week_of(store, SESSIONS, _now(MON, "17:00")).soon == (3, 0)

    store.save_list(MON, listing([*ROWS, future("NSE", 60, "IDEA", str(TUE))]).encode())
    week = week_of(store, SESSIONS, _now(MON, "17:00"))

    assert week.soon == (4, 1)
    assert "1 of the 4 contracts that expire by 4 January" in text_of(as_json(week))


def test_the_week_before_is_counted_afresh_too(store):
    _hold(store, *EVERY)
    monday = date(2027, 1, 4)
    store.save_list(monday, listing([r for r in ROWS if "2026" not in str(r)]).encode())

    before, this = last_weeks(store, SESSIONS, _now(monday, "17:00"))

    assert (before.monday, before.through, before.mcx_through) == (MON, FRI, FRI)
    assert before.is_complete
    assert (this.monday, this.through) == (monday, monday)
    assert not this.is_complete


def test_what_expired_since_is_no_open_work_of_the_week_before(store):
    _hold(store, 13, 2885, 50, 101, 102, 400, 300)
    _hold(store, 200, to=WED)
    tuesday, wednesday = date(2027, 1, 5), date(2027, 1, 6)
    for day in (tuesday, wednesday):
        alive = [r for r in ROWS[3:] if r["SM_EXPIRY_DATE"] >= str(day)]
        store.save_list(day, listing([*ROWS[:3], *alive]).encode())

    before, _ = last_weeks(store, SESSIONS, _now(wednesday, "17:00"))

    assert before.missing == {"expired, asked for once more": {"NSE options": 1}}
    text = text_of(as_json(before))
    assert "there is time" not in text
    # Its weekend goes on until Monday's 08:55.
    early = week_of(store, SESSIONS, _now(date(2027, 1, 4), "08:00"))
    assert "there is time" in text_of(as_json(early))
    assert "Not complete" in text


def test_a_week_before_the_job_began_is_not_judged(store):
    weeks = last_weeks(store, SESSIONS, _now(TUE, "17:00"))

    assert [week.monday for week in weeks] == [MON]


def test_a_job_that_began_within_the_week_says_so(tmp_path):
    with Store(tmp_path / "late") as store:
        store.save_list(WED, listing(ROWS).encode())

        week = week_of(store, SESSIONS, _now(THU, "17:00"))

    assert week.since == WED
    assert "began on Wednesday 30" in text_of(as_json(week))


def test_what_a_full_day_left_is_finished_over_the_break(tmp_path):
    """The operator's rule: what Monday to Friday left is completed on the free days."""
    bench = Bench(tmp_path)
    free = Sessions(frozenset({WED, THU, FRI}))
    bench.run = Run(
        bench.store,
        bench.dhan,
        FakeKeeper(),
        free,
        fetch_list=bench._fetch,
        files=bench,
        pace=Pace(clock=bench.clock, sleep=bench.clock.sleep, per_day=6),
        clock=bench.clock,
        sleep=bench.clock.sleep,
        say=bench.said.append,
        workers=1,
    )
    bench.run._free_bytes = lambda: 2**40
    seen = []

    for _ in range(12):
        report = bench.run.once()
        now = datetime.fromtimestamp(bench.clock.now, IST)
        seen.append(week_of(bench.store, free, now).is_complete)
        if report.stopped is None:
            break
        bench.clock.now = report.resume_at
    bench.store.close()

    assert seen[0] is False
    assert seen[-1] is True
    assert datetime.fromtimestamp(bench.clock.now, IST).date() in (WED, THU)
