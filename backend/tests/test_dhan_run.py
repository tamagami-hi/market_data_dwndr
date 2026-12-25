"""One run of the job against an invented Dhan: order, refusals, what a restart finds."""

from __future__ import annotations

import weakref
from datetime import date, datetime

import pytest
from dhan_world import (
    IST,
    Clock,
    FakeDhan,
    FakeKeeper,
    at,
    future,
    index,
    listing,
    option,
    stock,
)

from app.candles_dhan.asker import Job
from app.candles_dhan.blockwatch import BlockWatch
from app.candles_dhan.client import (
    INTRADAY,
    Account,
    Blocked,
    BlockWarning,
    RateLimited,
    Reply,
    ServerTrouble,
    TokenRefused,
)
from app.candles_dhan.order import Phase
from app.candles_dhan.pace import Pace
from app.candles_dhan.run import Run
from app.candles_dhan.sessions import Sessions
from app.candles_dhan.store import Store
from app.candles_dhan.token import NoToken

MON, TUE, WED = date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)
EVENING = at(TUE, "16:00")
STRIKES = range(25_000, 25_800, 100)
CALLS = {strike: 100 + n for n, strike in enumerate(STRIKES)}


def _rows(day, price, clocks=("09:15", "15:29")):
    return [(at(day, clock), price, price, price, price, 75, 100) for clock in clocks]


def _list_rows():
    return [
        index("NSE", 13, "NIFTY"),
        index("NSE", 21, "INDIA VIX"),
        stock(2885, "RELIANCE"),
        future("NSE", 50, "NIFTY", "2026-12-29"),
        future("NSE", 51, "NIFTY", "2027-01-25"),
        *(option("NSE", i, "NIFTY", "2026-12-29", k, "CE") for k, i in CALLS.items()),
        option("NSE", 200, "NIFTY", "2027-01-05", 25_000, "CE", flag="W"),
        future("MCX", 300, "GOLD", "2026-12-29", kind="FUTCOM", segment="M"),
    ]


def _candles():
    both = {i: _rows(MON, 50.0) + _rows(TUE, 51.0) for i in (50, 51, 200, *CALLS.values())}
    found = {("NSE_FNO", i): rows for i, rows in both.items()}
    found[("IDX_I", 13)] = _rows(MON, 25_300.0) + _rows(TUE, 25_410.0)
    found[("IDX_I", 21)] = _rows(MON, 14.0) + _rows(TUE, 14.1)
    found[("NSE_EQ", 2885)] = _rows(MON, 1_500.0) + _rows(TUE, 1_510.0)
    found[("MCX_COMM", 300)] = _rows(TUE, 98_000.0, ("09:00", "15:00", "23:29"))
    return found


class Bench:
    since = None

    def __init__(self, root, now=EVENING, keeper=None, sessions=None, **pace):
        self.clock = Clock(now)
        self.sessions = sessions or Sessions()
        self.dhan = FakeDhan(_candles())
        self.keeper = keeper or FakeKeeper()
        self.store = Store(root)
        self.said: list[str] = []
        self.built: list[str] = []
        self.list_calls = 0
        self.list_rows = _list_rows()
        self._pace = pace
        self.run = self.new_run()

    def new_run(self, watch=None):
        run = Run(
            self.store,
            self.dhan,
            self.keeper,
            self.sessions,
            fetch_list=self._fetch,
            files=self,
            pace=Pace(clock=self.clock, sleep=self.clock.sleep, **self._pace),
            watch=watch,
            clock=self.clock,
            sleep=self.clock.sleep,
            say=self.said.append,
            workers=1,
        )

        run._free_bytes = lambda: 2**40
        return run

    def _fetch(self):
        self.list_calls += 1
        return listing(self.list_rows).encode()

    def build(self, session, mcx_day):
        self.built.append(f"{session} {mcx_day}")

    def rows(self, item, day):
        return self.store.rows(item, day, day)

    def settle(self, session, mcx_day):
        self.built.append("settled")

    def is_saved(self, item, day):
        return False

    def add_missing(self, session, live, lacking, *, until=None):
        return []

    def held(self, segment, security):
        items = [i for d in (MON, TUE) for i in self.store.instruments(d)]
        item = next(i for i in items if (i.segment, i.security_id) == (segment, security))
        return self.store.held(item).to


@pytest.fixture
def bench(tmp_path):
    made = []

    def make(**changes):
        made.append(Bench(tmp_path, **changes))
        return made[-1]

    yield make
    for one in made:
        one.store.close()


def test_a_night_asks_everything_once_in_order_and_holds_it(bench):
    b = bench()

    report = b.run.once()

    ids = b.dhan.ids()
    assert ids[:3] == [13, 21, 50]  # NIFTY first of all, then the future that expires
    assert set(ids[3:11]) == set(CALLS.values())
    # MCX's future once more before its evening: was it listed longer than one window?
    assert ids[11:] == [300, 51, 2885, 200, 300, 300]
    assert b.held("NSE_FNO", 104) == TUE
    assert report.stopped is None
    assert report.asked == len(ids)
    assert b.store.requests(TUE) == len(ids)
    assert b.built[-2:] == [f"{TUE} {MON}", "settled"]


def test_a_second_run_the_same_evening_asks_nothing(bench):
    b = bench()
    b.run.once()
    before = len(b.dhan.asked)

    b.run.once()

    assert len(b.dhan.asked) == before


def test_strikes_expiring_today_are_asked_from_the_money_outward(bench):
    b = bench()

    b.run.once()

    # NIFTY closed at 25,410: 25,400 first.
    assert b.dhan.ids()[3:7] == [CALLS[25_400], CALLS[25_500], CALLS[25_300], CALLS[25_600]]


def test_mcx_is_asked_again_once_its_day_is_over(bench):
    b = bench()
    b.run.once()
    assert b.held("MCX_COMM", 300) == MON
    before = len(b.dhan.asked)

    b.clock.now = at(TUE, "23:57")
    b.run.once()

    assert b.dhan.ids()[before:] == [300]
    assert b.held("MCX_COMM", 300) == TUE


def test_an_expiry_dhan_no_longer_serves_is_given_up_after_six_and_remembered(bench):
    b = bench()
    refused = Reply('{"errorCode": "DH-907"}', "DH-907")
    calls = CALLS.values()
    b.dhan.before = lambda ask, _: refused if ask.instrument.security_id in calls else None

    report = b.run.once()

    by_contract = [a for a in b.dhan.asked if a.path == INTRADAY]
    asked = [a for a in by_contract if a.instrument.security_id in calls]
    assert len(asked) == 6
    assert [u.name for u in b.store.unserved()] == ["NIFTY"]
    assert report.unserved == ["NSE NIFTY 2026-12-29"]


def test_an_expiry_answered_without_todays_candles_is_not_served_either(bench):
    b = bench()
    for security in CALLS.values():
        b.dhan.candles[("NSE_FNO", security)] = _rows(MON, 50.0)

    assert b.run.once().unserved == ["NSE NIFTY 2026-12-29"]


def test_what_a_missed_night_left_is_tried_once_more(bench):
    b = bench(now=at(WED, "16:00"))
    for key in (("IDX_I", 13), ("IDX_I", 21)):
        b.dhan.candles[key] += _rows(WED, 25_400.0)
    with_monday_list = listing(b.list_rows).encode()
    b.store.save_list(MON, with_monday_list)

    b.run.once()

    asks = {a.instrument.security_id: a for a in b.dhan.asked}
    assert asks[50].last == TUE
    assert asks[104].last == TUE


def test_nothing_else_is_asked_until_nifty_has_the_days_candles(bench):
    b = bench()
    b.dhan.candles[("IDX_I", 13)] = _rows(MON, 25_300.0)

    report = b.run.once()

    assert b.dhan.ids() == [13]
    assert "NIFTY" in report.stopped
    assert report.resume_at == EVENING + 600


def test_after_an_hour_without_nifty_the_rest_is_asked_but_nothing_counts_as_held(bench):
    b = bench()
    b.dhan.candles[("IDX_I", 13)] = _rows(MON, 25_300.0)
    for _ in range(6):
        b.clock.now = b.run.once().resume_at

    report = b.run.once()

    assert report.stopped is None
    assert 2885 in b.dhan.ids()
    assert b.held("NSE_EQ", 2885) is None


def test_stamps_that_begin_at_0916_stop_the_day_files_and_say_so(bench):
    b = bench()
    b.dhan.candles[("IDX_I", 13)] = _rows(TUE, 25_410.0, ("09:16", "15:30"))

    report = b.run.once()

    assert b.built == []
    assert any("09:16" in note for note in report.notes)


def test_a_refused_token_is_fetched_again_and_the_question_repeated(bench):
    b = bench()

    def refuse_the_first(ask, token):
        if token == "T0":
            raise TokenRefused("HTTP 401, DH-901")

    b.dhan.before = refuse_the_first

    assert b.run.once().stopped is None
    assert b.keeper.refusals == ["T0"]
    assert b.dhan.ids()[:2] == [13, 13]


def test_two_tokens_refused_in_a_row_stop_the_run(bench):
    b = bench()

    def refuse(ask, token):
        raise TokenRefused("HTTP 401, DH-901")

    b.dhan.before = refuse
    report = b.run.once()

    assert len(b.dhan.asked) == 2
    assert "token" in report.stopped


def test_no_token_for_a_while_is_waited_for_and_no_token_at_all_stops(bench):
    b = bench(keeper=FakeKeeper(NoToken("not yet", EVENING + 300)))
    assert b.run.once().stopped is None

    b.keeper.failures = [NoToken("the code was refused", None)]
    b.clock.now = at(TUE, "23:57")
    report = b.run.once()

    assert report.stopped == "the code was refused"
    assert report.resume_at is None


def test_an_inactive_data_plan_stops_at_the_first_question(bench):
    b = bench()

    def refuse(ask, token):
        raise Blocked("HTTP 403, DH-902")

    b.dhan.before = refuse
    report = b.run.once()

    assert len(b.dhan.asked) == 1
    assert "data" in report.stopped and "DH-902" in report.stopped


def test_a_server_error_is_tried_again_and_then_left_for_the_end(bench):
    b = bench()
    troubles = {"left": 5}

    def trouble(ask, token):
        if ask.instrument.security_id == 2885 and troubles["left"]:
            troubles["left"] -= 1
            raise ServerTrouble("HTTP 502")

    b.dhan.before = trouble
    report = b.run.once()

    assert b.dhan.ids().count(2885) == 6
    assert b.dhan.ids()[-1] == 2885
    assert b.held("NSE_EQ", 2885) == TUE
    assert report.failed == []


def test_what_still_fails_at_the_end_is_named_and_noted(bench):
    b = bench()

    def trouble(ask, token):
        if ask.instrument.security_id == 2885:
            raise ServerTrouble("HTTP 502")

    b.dhan.before = trouble
    report = b.run.once()

    assert report.failed == ["NSE_EQ 2885 RELIANCE"]
    [item] = [i for i in b.store.instruments(TUE) if i.security_id == 2885]
    assert b.store.failures(item) == 1


def test_servers_that_are_down_stop_the_run_for_a_quarter_of_an_hour(bench):
    b = bench()

    def trouble(ask, token):
        if ask.instrument.security_id != 13:
            raise ServerTrouble("HTTP 503")

    b.dhan.before = trouble
    report = b.run.once()

    assert "503" in report.stopped
    assert report.resume_at == pytest.approx(b.clock.now + 900)
    assert len(b.dhan.asked) < 60


def test_the_fifth_refusal_for_pace_waits_for_the_next_hour(bench):
    b = bench()

    def refuse(ask, token):
        raise RateLimited("HTTP 429, DH-904")

    b.dhan.before = refuse
    report = b.run.once()

    assert len(b.dhan.asked) == 5
    assert "too many requests" in report.stopped
    assert datetime.fromtimestamp(report.resume_at, IST).strftime("%H:%M") == "17:01"


def test_the_days_share_ends_the_run_until_midnight(bench):
    b = bench(per_day=5)

    report = b.run.once()

    assert len(b.dhan.asked) == 5
    assert report.resume_at == at(WED, "00:00")


def _add_far_expiries(b, count):
    """Many contracts nobody's day file waits for: the last phase of a night."""
    b.list_rows += [
        option("BSE", 1_000 + n, f"S{n:03}", "2027-01-28", 100, "CE", kind="OPTSTK")
        for n in range(count)
    ]


def test_a_long_night_plans_afresh_when_mcx_closes(bench):
    b = bench(now=at(TUE, "23:55"))
    _add_far_expiries(b, 400)

    report = b.run.once()

    assert report.stopped == "a day has closed"
    assert report.resume_at == pytest.approx(b.clock.now)
    assert at(TUE, "23:56") <= b.clock.now < at(TUE, "23:57")
    before = len(b.dhan.asked)
    b.run.once()
    assert b.dhan.ids()[before] == 300  # MCX's expiring future, before the rest goes on


def test_before_an_evening_the_rest_leaves_the_days_share_to_what_expires(bench):
    b = bench(now=at(WED, "08:32"), per_day=60_020)
    _add_far_expiries(b, 400)

    report = b.run.once()

    assert "60,000 requests are kept" in report.stopped
    assert report.resume_at == at(WED, "16:00")
    assert b.store.requests(WED) == 20  # 15 that a day file waits for, and 5 of the rest


def test_the_night_leaves_the_morning_its_share_as_well(bench):
    b = bench(now=at(WED, "02:00"), per_day=64_320)
    _add_far_expiries(b, 400)

    report = b.run.once()

    assert "64,300 requests are kept" in report.stopped
    assert report.resume_at == at(WED, "08:31") + 37
    assert b.store.requests(WED) == 20


def test_the_night_ends_at_six_wherever_the_run_is(bench):
    b = bench(now=at(WED, "05:59"))
    b.dhan.before = lambda ask, token: b.clock.sleep(25)

    report = b.run.once()

    assert report.stopped == "the night's download is over"
    assert report.resume_at == at(WED, "08:31") + 37
    assert 1 <= len(b.dhan.asked) <= 3


def test_on_a_day_without_an_evening_session_the_rest_may_use_all_of_it(bench):
    saturday = date(2027, 1, 2)
    b = bench(now=at(saturday, "10:00"), per_day=50)
    for security, price in ((13, 25_300.0), (21, 14.0)):
        b.dhan.candles[("IDX_I", security)] += _rows(date(2027, 1, 1), price)
    _add_far_expiries(b, 400)

    b.run.once()

    assert b.store.requests(saturday) == 50


def test_the_quiet_hours_end_the_run_wherever_it_is(bench):
    b = bench(now=at(WED, "08:58"))
    b.dhan.before = lambda ask, token: b.clock.sleep(25)

    report = b.run.once()

    assert report.stopped == "the market's hours begin"
    assert 1 <= len(b.dhan.asked) <= 4


def test_a_deadline_ends_the_run_and_it_goes_on_from_there(bench):
    # In a day without a market, where no pause comes first.
    b = bench(now=at(WED, "10:31"), sessions=Sessions(frozenset({WED})))
    b.run.deadline = at(WED, "10:31") + 2

    report = b.run.once()

    assert report.stopped == "the morning's token is due"
    assert report.resume_at == b.run.deadline
    assert 1 <= len(b.dhan.asked) <= 7


def test_an_unreadable_answer_is_kept_and_counts_as_a_failure(bench):
    b = bench()
    odd = Reply('{"timestamp": [1], "open": []}')
    b.dhan.before = lambda ask, _: odd if ask.instrument.security_id == 2885 else None

    report = b.run.once()

    assert report.failed == ["NSE_EQ 2885 RELIANCE"]
    assert b.held("NSE_EQ", 2885) is None


def test_odd_candles_are_counted_in_the_report(bench):
    b = bench()
    b.dhan.candles[("NSE_EQ", 2885)] = [(at(TUE, "09:15"), 1.0, 1.001, 1.0, 1.0, 1)]

    assert b.run.once().odd == {"price": 1}


def test_the_list_is_fetched_once_an_evening_and_an_old_one_serves_when_it_fails(bench):
    b = bench()
    b.run.once()
    b.run.once()
    assert b.list_calls == 1

    b.clock.now = at(WED, "16:00")
    b.list_rows = []
    report = b.run.once()

    assert b.list_calls == 2
    assert any("list" in note for note in report.notes)
    assert 13 in b.dhan.ids()


def test_without_any_list_the_run_waits(bench):
    b = bench()
    b.list_rows = []

    report = b.run.once()

    assert b.dhan.asked == []
    assert report.resume_at == EVENING + 600


def test_a_stop_ends_the_run_after_the_question_in_hand(bench):
    b = bench()
    b.dhan.before = lambda ask, token: b.run.stop() if len(b.dhan.asked) == 3 else None

    report = b.run.once()

    assert len(b.dhan.asked) == 3
    assert report.stopped == "asked to stop"
    assert b.held("NSE_FNO", 50) == TUE


def test_a_job_of_several_windows_is_asked_oldest_first(bench):
    b = bench()
    b.run.once()
    item = next(i for i in b.store.instruments(TUE) if i.security_id == 2885)

    job = Job.of(item, b.store.held(item), date(2027, 6, 30), None, whole=True)

    assert [ask.first for ask in job.asks] == sorted(ask.first for ask in job.asks)
    assert job.asks[0].first == TUE
    assert job.asks[-1].last == date(2027, 6, 30)


def test_the_candles_of_a_long_work_are_let_go_one_by_one(bench):
    """2,900 shares with 90 days each are nearly 4 GB: the job was ended for it twice."""
    b = bench()
    keep_each, kept, most_alive = b.run.keep_each, [], []

    def watched(job, answers):
        rows, trouble = keep_each(job, answers)
        kept.append(weakref.ref(rows))
        most_alive.append(sum(ref() is not None for ref in kept))
        return rows, trouble

    b.run.keep_each = watched
    b.run.once()

    assert len(kept) > 10
    # The one just read, and the one before it, whose name is not given anew yet.
    assert max(most_alive) <= 2


def test_the_report_counts_by_phase(bench):
    report = bench().run.once()

    assert report.phases[Phase.EXPIRING] == {"asked": 9, "with candles": 9}
    assert report.phases[Phase.SPOTS] == {"asked": 2, "with candles": 2}


# --- before a night starts, and when Dhan warns ------------------------------------------


def test_a_data_plan_that_is_not_active_stops_the_night_before_the_first_question(bench):
    b = bench()
    b.dhan.account = lambda token: Account("Deactive", "2026-12-20 09:37:52.0")

    report = b.run.once()

    assert b.dhan.asked == []
    assert "data plan" in report.stopped
    assert "2026-12-20" in report.stopped
    assert report.resume_at == b.clock.now + 3_600


def test_an_account_dhan_says_nothing_clear_about_is_no_reason_to_lose_a_night(bench):
    for silent in (Account(), Account("NA"), ServerTrouble("HTTP 500"), RateLimited("HTTP 429")):
        b = bench()

        def said(token, silent=silent):
            if isinstance(silent, Exception):
                raise silent
            return silent

        b.dhan.account = said
        report = b.run.once()
        b.store.close()

        assert report.stopped is None
        assert any("profile" in note for note in report.notes)


def test_a_token_the_profile_refuses_is_fetched_again_before_the_night(bench):
    b = bench()

    def said(token):
        if token == "T0":
            raise TokenRefused("HTTP 401")
        return Account("Active")

    b.dhan.account = said

    assert b.run.once().stopped is None
    assert b.keeper.refusals == ["T0"]


def test_after_a_warning_of_a_block_nothing_is_sent_for_an_hour(bench):
    b = bench()

    def warn(ask, token):
        if len(b.dhan.asked) == 3:
            raise BlockWarning("HTTP 200, 805")

    b.dhan.before = warn
    report = b.run.once()

    assert len(b.dhan.asked) == 3
    assert "block the account" in report.stopped
    assert report.resume_at == b.clock.now + 3_600

    # Something else wakes the job before the hour is over.
    b.clock.now += 1_800
    assert "block the account" in b.run.once().stopped
    assert len(b.dhan.asked) == 3

    b.clock.now += 1_800
    began = b.clock.now
    assert b.run.once().stopped is None
    assert (b.clock.now - began) / (len(b.dhan.asked) - 3) > 1.3  # four times slower


def test_a_restart_does_not_forget_a_warning(bench, tmp_path):
    kept = tmp_path / "block-warning.json"
    b = bench()
    b.run = b.new_run(BlockWatch(kept, b.clock))

    def warn(ask, token):
        raise BlockWarning("HTTP 200, 805")

    b.dhan.before = warn
    b.run.once()
    b.clock.now += 1_800
    b.dhan.before = lambda ask, token: None

    again = b.new_run(BlockWatch(kept, b.clock)).once()
    assert len(b.dhan.asked) == 1
    assert "block the account" in again.stopped

    b.clock.now = again.resume_at
    began = b.clock.now
    b.new_run(BlockWatch(kept, b.clock)).once()
    assert (b.clock.now - began) / (len(b.dhan.asked) - 1) > 1.3  # and still slower


def test_a_second_warning_after_a_restart_is_still_the_second(bench, tmp_path):
    clock = Clock(at(TUE, "17:00"))
    kept = tmp_path / "block-warning.json"

    assert BlockWatch(kept, clock).note() == (at(TUE, "18:00"), False)
    clock.now = at(TUE, "18:30")
    assert BlockWatch(kept, clock).note() == (at(WED, "00:00"), True)
    clock.now = at(WED, "03:00")
    assert BlockWatch(kept, clock).is_recent  # the first hours after it stay slow
    clock.now = at(WED, "16:00")
    assert not BlockWatch(kept, clock).is_recent
    assert BlockWatch(kept, clock).until is None
    assert BlockWatch(kept, clock).note() == (at(WED, "17:00"), False)


def test_a_damaged_warning_file_does_not_stop_the_job(tmp_path):
    kept = tmp_path / "block-warning.json"
    kept.write_text('{"until": "soon"}')

    assert BlockWatch(kept, Clock(at(TUE, "17:00"))).until is None


def test_a_second_warning_the_same_day_ends_the_day(bench):
    b = bench()

    def warn(ask, token):
        raise BlockWarning("HTTP 200, 805")

    b.dhan.before = warn
    b.clock.now = b.run.once().resume_at
    report = b.run.once()

    assert len(b.dhan.asked) == 2
    assert report.resume_at == at(WED, "00:00")


def test_the_list_is_not_fetched_either_in_the_markets_hours(bench):
    b = bench(now=at(TUE, "11:00"))
    b.run._fetch_list = lambda: Sessions().check_open(datetime.fromtimestamp(b.clock.now, IST))

    report = b.run.once()

    assert report.stopped == "the market's hours begin"
    assert report.resume_at == at(TUE, "16:00")


@pytest.mark.parametrize(
    ("clock", "sessions", "writes"),
    [
        ("05:59", None, True),  # the night is over: there is time to write
        ("08:58", None, False),  # the live capture starts
        ("07:29", Sessions(frozenset({WED})), True),  # the operator's login on a free day
        ("10:31", Sessions(frozenset({WED})), False),  # the deadline
    ],
)
def test_a_run_that_is_cut_short_writes_its_files_only_if_there_is_time(
    bench, clock, sessions, writes
):
    b = bench(now=at(WED, clock), **({"sessions": sessions} if sessions else {}))
    b.run.deadline = at(WED, "10:31") + 37 if clock == "10:31" else None
    b.dhan.before = lambda ask, token: b.clock.sleep(25)
    settled = []
    b.run._files.settle = lambda *days: settled.append(days) or []

    assert b.run.once().stopped is not None

    assert bool(settled) is writes
