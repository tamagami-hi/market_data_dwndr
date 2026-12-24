"""What a night asks, in which order: what expires today can never be asked again."""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise

from app.candles_dhan.instruments import Instrument
from app.candles_dhan.order import Phase, Work, first_day, plan, windows
from app.candles_dhan.store import Held, key_of

MON, TUE = date(2026, 12, 28), date(2026, 12, 29)
WED, THU, FRI = date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)
WEEKLY, MONTH, FAR = date(2027, 1, 5), date(2027, 1, 25), date(2027, 2, 23)


class World:
    def __init__(self):
        self.security = 100
        self.items: list[Instrument] = []

    def add(self, exchange, segment, kind, name, expiry=None, strike=0, side="", series=""):
        self.security += 1
        given = (exchange, segment, self.security, kind, name, series, expiry, strike, side, "M")
        self.items.append(Instrument(*given))
        return self.items[-1]


def _world() -> World:
    world = World()
    for exchange, name in (
        ("NSE", "NIFTY AUTO"),
        ("BSE", "SENSEX"),
        ("NSE", "NIFTY"),
        ("NSE", "INDIA VIX"),
    ):
        world.add(exchange, "IDX_I", "INDEX", name)
    for name in ("RELIANCE", "TCS"):
        world.add("NSE", "NSE_EQ", "EQUITY", name, series="EQ")
    for expiry in (TUE, MONTH):
        world.add("NSE", "NSE_FNO", "FUTIDX", "NIFTY", expiry)
        world.add("NSE", "NSE_FNO", "FUTSTK", "RELIANCE", expiry)
    world.add("BSE", "BSE_FNO", "FUTSTK", "RELIANCE", THU)
    chains = (
        ("NSE", "NSE_FNO", "OPTSTK", "RELIANCE", (TUE, MONTH, FAR)),
        ("NSE", "NSE_FNO", "OPTIDX", "NIFTY", (TUE, WEEKLY, MONTH, FAR)),
        ("NSE", "NSE_FNO", "OPTIDX", "BANKNIFTY", (TUE, MONTH)),
        ("BSE", "BSE_FNO", "OPTIDX", "SENSEX", (THU, date(2027, 1, 7))),
        ("BSE", "BSE_FNO", "OPTSTK", "TCS", (THU, date(2027, 1, 28))),
        ("MCX", "MCX_COMM", "OPTFUT", "GOLD", (TUE, date(2027, 1, 29), FAR)),
    )
    for exchange, segment, kind, name, expiries in chains:
        for expiry in expiries:
            world.add(exchange, segment, kind, name, expiry, 100_00, "CE")
    world.add("MCX", "MCX_COMM", "FUTCOM", "GOLD", TUE)
    world.add("MCX", "MCX_COMM", "FUTCOM", "GOLD", FAR)
    return world


def _titles(work: list[Work], phase: Phase) -> list[str]:
    return [item.title for item in work if item.phase is phase]


def _plan(world, held=None, **changes) -> list[Work]:
    given = {"session": TUE, "mcx_day": MON, "evening_of": TUE, "finish": False, "late": []}
    return plan(world.items, held or {}, **(given | changes))


def test_the_phases_come_in_the_order_of_what_would_be_lost():
    order = list(dict.fromkeys(work.phase for work in _plan(_world())))

    assert order == [
        Phase.SPOTS,
        Phase.EXPIRING,
        Phase.MCX_EARLY,
        Phase.NEAREST,
        Phase.FUTURES,
        Phase.CASH,
        Phase.LATER,
        Phase.MCX,
        Phase.REST,
    ]


def test_india_vix_and_the_two_first_indices_lead():
    [spots] = [work for work in _plan(_world()) if work.phase is Phase.SPOTS]

    assert [i.name for i in spots.items] == ["INDIA VIX", "NIFTY", "SENSEX", "NIFTY AUTO"]


def test_of_what_expires_today_futures_come_first_because_nothing_can_replace_them():
    assert _titles(_plan(_world()), Phase.EXPIRING) == [
        "NSE futures 2026-12-29",
        "NSE NIFTY 2026-12-29",
        "NSE BANKNIFTY 2026-12-29",
        "NSE RELIANCE 2026-12-29",
    ]


def test_the_nearest_chains_are_those_that_have_not_just_expired():
    work = _plan(_world(), session=WED, evening_of=WED)

    assert _titles(work, Phase.EXPIRING) == []
    assert _titles(work, Phase.NEAREST) == [
        "NSE NIFTY 2027-01-05",
        "BSE SENSEX 2026-12-31",
        "NSE BANKNIFTY 2027-01-25",
        "NSE RELIANCE 2027-01-25",
    ]


def test_every_later_expiry_of_nifty_and_sensex_is_asked_nightly_and_no_others():
    assert _titles(_plan(_world()), Phase.LATER) == [
        "NSE NIFTY 2027-01-05",
        "BSE SENSEX 2027-01-07",
        "NSE NIFTY 2027-01-25",
        "NSE NIFTY 2027-02-23",
    ]


def test_what_expires_on_mcx_today_is_asked_in_the_evening_and_again_once_the_day_is_over():
    evening = _plan(_world())
    [early] = [work for work in evening if work.phase is Phase.MCX_EARLY]
    assert {i.expiry for i in early.items} == {TUE}
    assert (early.through, early.whole) == (TUE, False)

    night = _plan(_world(), mcx_day=TUE)
    assert _titles(night, Phase.MCX_EARLY) == []
    assert _titles(night, Phase.MCX)[:2] == ["MCX futures 2026-12-29", "MCX GOLD 2026-12-29"]
    assert all(w.through == TUE and w.whole for w in night if w.phase is Phase.MCX)


def test_everything_is_asked_once_a_night_at_most():
    world = _world()
    asked = [key_of(i) for w in _plan(world, finish=True) if w.whole for i in w.items]

    assert len(asked) == len(set(asked)) == len(world.items)


def test_what_is_held_to_the_session_is_not_asked_again():
    world = _world()
    held = {key_of(item): Held(to=TUE) for item in world.items}

    assert [w.phase for w in _plan(world, held, finish=True)] == [Phase.MCX_EARLY]


def _far_group(world: World) -> Instrument:
    return next(i for i in world.items if i.name == "RELIANCE" and i.expiry == FAR)


def test_the_rest_waits_a_week_unless_the_week_is_being_finished():
    world = _world()
    far = _far_group(world)

    def asked(days_ago, **more):
        held = {key_of(far): Held(to=TUE - timedelta(days=days_ago))}
        return far in [i for w in _plan(world, held, **more) for i in w.items]

    assert not asked(1)
    assert asked(7)
    assert asked(1, finish=True)


def test_the_rest_starts_with_what_expires_soon_and_then_the_longest_unasked():
    world = _world()
    held = {
        key_of(i): Held(to=MON if i.expiry == THU else TUE - timedelta(days=8))
        for i in world.items
        if i.expiry in (THU, FAR) and i.is_option
    }
    first_two = _titles(_plan(world, held), Phase.REST)[:2]

    assert first_two[0] == "BSE TCS 2026-12-31"
    # Never asked at all comes before asked eight days ago.
    assert first_two[1] == "NSE BANKNIFTY 2027-01-25"


def test_contracts_that_expired_unheld_are_tried_once_more_after_todays():
    world = _world()
    missed = Instrument("NSE", "NSE_FNO", 9, "OPTIDX", "NIFTY", "", MON, 100, "CE", "W")

    work = _plan(world, late=[missed])

    [late] = [w for w in work if w.phase is Phase.LATE]
    assert (late.title, late.through, late.items) == ("NSE NIFTY 2026-12-28", MON, (missed,))
    order = list(dict.fromkeys(w.phase for w in work))
    assert order.index(Phase.EXPIRING) < order.index(Phase.LATE) < order.index(Phase.NEAREST)


def test_a_first_ask_covers_the_most_one_request_may():
    first = first_day(Held(), TUE, None)

    assert first == TUE - timedelta(days=87)
    assert windows(first, TUE) == [(first, TUE)]


def test_a_contract_listed_since_is_not_asked_for_days_before_it():
    assert first_day(Held(), TUE, date(2026, 12, 21)) == date(2026, 12, 21)


def test_the_day_of_the_last_candle_is_asked_again():
    assert first_day(Held(to=MON, last_day=MON), TUE, None) == MON
    # One request covers the window, so a quiet contract is asked from its last candle...
    assert first_day(Held(to=MON, last_day=date(2026, 11, 3)), TUE, None) == date(2026, 11, 3)
    # ...and one that never had any from the window's start.
    assert first_day(Held(to=MON), TUE, None) == TUE - timedelta(days=87)


def test_after_a_long_absence_it_goes_on_a_week_before_where_it_stopped():
    stopped = date(2026, 6, 1)

    assert first_day(Held(to=stopped, last_day=date(2026, 3, 2)), TUE, None) == date(2026, 5, 25)
    assert first_day(Held(to=stopped, last_day=stopped), TUE, None) == stopped
    assert first_day(Held(to=stopped), TUE, None) == stopped + timedelta(days=1)


def test_a_long_absence_is_asked_in_pieces_oldest_first():
    first = date(2026, 6, 1)

    pieces = windows(first, TUE)

    assert pieces[0] == (first, first + timedelta(days=87))
    assert pieces[-1][1] == TUE
    assert all((b - a).days < 88 for a, b in pieces)
    assert all(b[0] == a[1] + timedelta(days=1) for a, b in pairwise(pieces))
