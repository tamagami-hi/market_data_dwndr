"""Options Dhan no longer serves by contract: asked by distance from the money instead."""

from __future__ import annotations

import json
from datetime import date

import dhan_tree as market
import pytest
from dhan_world import at
from test_dhan_build import MON, TUE, WED, Evenings, without_disk_syncs

from app.candles_dhan.client import ROLLING, Ask, Reply
from app.candles_dhan.dayfile import source_of
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.rolling import offsets_of, strikes_of

DAY = date(2026, 12, 29)
CALL = Instrument("NSE", "NSE_FNO", 1, "OPTIDX", "NIFTY", "", DAY, 2_500_000, "CE", "M")
T = [at(DAY, clock) for clock in ("09:15", "09:16", "09:17")]


@pytest.fixture(autouse=True)
def _no_disk_syncs(monkeypatch):
    without_disk_syncs(monkeypatch)


def _reply(rows, side="ce"):
    """Rows of (epoch, strike, price, volume, oi) as the fallback's lists."""
    names = ("timestamp", "strike", "open", "volume", "oi")
    part = {name: [row[i] for row in rows] for i, name in enumerate(names)}
    part |= {name: part["open"] for name in ("high", "low", "close")}
    part |= {"iv": [13.5] * len(rows), "spot": [25_010.0] * len(rows)}
    data = {"ce": None, "pe": None} | {side: part}
    return Reply(json.dumps({"data": data}))


def _strikes(*replies):
    return strikes_of([reply.text for reply in replies], DAY)


def test_each_strike_gets_the_minutes_in_which_some_distance_named_it():
    atm = _reply([(T[0], 25_000.0, 10.0, 5, 90), (T[1], 25_050.0, 8.0, 6, 80)])
    above = _reply([(T[0], 25_050.0, 7.0, 1, 81), (T[1], 25_100.0, 6.0, 2, 70)])

    found = _strikes(atm, above)

    assert found.odd == {}
    assert sorted(found.rows) == [(2_500_000, "CE"), (2_505_000, "CE"), (2_510_000, "CE")]
    assert found.rows[(2_505_000, "CE")].tolist() == [
        (T[0], 7, 700, 700, 700, 700, 1, 81),
        (T[1], 7, 800, 800, 800, 800, 6, 80),
    ]


def test_calls_and_puts_stay_apart():
    found = _strikes(
        _reply([(T[0], 25_000.0, 10.0, 5, 90)]), _reply([(T[0], 25_000.0, 11.0, 5, 90)], "pe")
    )

    assert found.rows[(2_500_000, "CE")]["open"].tolist() == [1_000]
    assert found.rows[(2_500_000, "PE")]["open"].tolist() == [1_100]


def test_two_answers_that_disagree_on_a_strikes_minute_leave_it_unknown():
    one = _reply([(T[0], 25_000.0, 10.0, 5, 90), (T[1], 25_000.0, 10.0, 5, 90)])
    other = _reply([(T[0], 25_000.0, 99.0, 5, 90), (T[2], 25_000.0, 10.0, 5, 90)])

    found = _strikes(one, other)

    assert found.rows[(2_500_000, "CE")]["stamp"].tolist() == [T[1], T[2]]
    assert found.odd == {"disagreed": 1}


def test_two_answers_that_agree_are_one_candle():
    same = _reply([(T[0], 25_000.0, 10.0, 5, 90)])

    found = _strikes(same, same)

    assert len(found.rows[(2_500_000, "CE")]) == 1
    assert found.odd == {}


@pytest.mark.parametrize(
    "text",
    [
        '{"data": {"ce": null, "pe": null}}',
        '{"data": {"ce": {"timestamp": [], "strike": []}, "pe": null}}',
        '{"errorCode": "DH-907"}',
        "<html>",
        '{"data": {"ce": {"timestamp": [1], "strike": []}}}',
    ],
)
def test_an_answer_without_candles_gives_no_strikes(text):
    assert strikes_of([text], DAY).rows == {}


@pytest.mark.parametrize(
    ("text", "odd"),
    [
        ('{"data": {"ce": null, "pe": null}}', {}),
        ('{"errorCode": "DH-907"}', {}),
        ('{"data": {"CE": {"timestamp": [1]}}}', {"unreadable": 1}),
        ('{"data": [1]}', {"unreadable": 1}),
        ('{"candles": []}', {"unreadable": 1}),
        ('{"data": {"ce": {"timestamp": [], "strike": []}}}', {}),
        ("<html>", {"unreadable": 1}),
        ('{"data": {"ce": {"timestamp": [1], "strike": []}}}', {"unreadable": 1}),
        ('{"data": {"ce": {"timestamp": [1], "strike": ["x"]}}}', {"strike": 1}),
        ('{"data": {"ce": {"timestamp": [1], "strike": [5]}}}', {"unreadable": 1}),
    ],
)
def test_what_was_not_understood_is_counted(text, odd):
    assert strikes_of([text], DAY).odd == odd


def test_other_days_and_odd_strikes_are_left_out():
    rows = [(at("2026-12-28", "09:15"), 25_000.0, 1.0, 1, 1), (T[0], None, 1.0, 1, 1)]

    assert _strikes(_reply(rows)).rows == {}


def test_an_index_is_asked_ten_strikes_each_way_and_a_stock_three():
    assert offsets_of(CALL) == [0, *(sign * n for n in range(1, 11) for sign in (1, -1))]
    stock = Instrument("NSE", "NSE_FNO", 1, "OPTSTK", "TCS", "", DAY, 100, "CE", "M")
    assert offsets_of(stock) == [0, 1, -1, 2, -2, 3, -3]


# --- the whole way: Dhan drops NIFTY's options on their last evening -------------------------


class Dropped(Evenings):
    """Dhan refuses NIFTY's expiring options by contract, and may know them by distance."""

    def __init__(self, root, *, knows_from=TUE, keep=False):
        super().__init__(root, source="dhan", keep=keep)
        self.knows_from = knows_from
        expiring = [i for i in market.contracts() if i.kind == "option" and i.name == "NIFTY"]
        self.expiring = {i.security: i for i in expiring if i.expiry == TUE}
        self.interfere = self._drop

    def _drop(self, ask):
        if ask.path == ROLLING:
            return self._by_distance(ask)
        gone = self.today >= TUE and ask.instrument.security_id in self.expiring
        return Reply('{"errorCode": "DH-907"}', "DH-907") if gone else None

    def _by_distance(self, ask):
        if self.today < self.knows_from:
            return Reply('{"data": {"ce": null, "pe": null}}')
        side = {"CALL": "CE", "PUT": "PE"}[ask.body["drvOptionType"]]
        offset = int(ask.body["strike"].removeprefix("ATM") or 0)
        spot = {r[0]: r[4] for r in market.candles(market.INDICES[0])}
        rows = []
        for item in self.expiring.values():
            for row in market.candles(item):
                atm = round(spot.get(row[0], spot[at(TUE, "15:39")]) / 50) * 50
                if row[0] >= at(TUE, "00:00") and (item.strike, item.side) == (
                    atm + 50 * offset,
                    side,
                ):
                    rows.append((row[0], item.strike, row[1], row[5], row[6]))
        return _reply(sorted(rows), side.lower())


@pytest.fixture
def dropped(tmp_path):
    made = []

    def make(**changes):
        made.append(Dropped(tmp_path, **changes))
        return made[-1]

    yield make
    for one in made:
        one.close()


def _chain(root, day):
    return root / f"1MIN/CHAIN/NSE/NIFTY/2026/{day}.bin.zst"


def _rolled(job):
    return [ask for ask in job.dhan.asked if ask.path == ROLLING]


def test_a_dropped_expiry_still_gets_its_chain_from_the_fallback(dropped, tmp_path):
    job = dropped()
    job.on(MON)
    report = job.on(TUE)

    assert report.unserved == ["NSE NIFTY 2026-12-29"]
    assert len(_rolled(job)) == 42
    assert _rolled(job)[0].body["securityId"] == "13"
    assert source_of(_chain(tmp_path, TUE)) == "dhan"
    # The spot, and with it every other file, does not wait for the options.
    assert _chain(tmp_path, MON).is_file()
    # The week tells the strikes that came this way from those that did not.
    assert 0 < len(job.store.near()) < len(job.expiring)


def test_the_fallback_is_asked_again_the_next_evening_if_it_knows_nothing_yet(dropped, tmp_path):
    job = dropped(knows_from=WED)
    job.on(MON)
    job.on(TUE)
    assert len(_rolled(job)) == 1
    assert not _chain(tmp_path, TUE).exists()

    job.on(WED)

    assert _chain(tmp_path, TUE).is_file()
    assert job.store.unserved() == []


def test_an_expiry_nothing_can_bring_back_is_given_up_after_a_week_and_named(dropped, tmp_path):
    job = dropped(knows_from=date(2027, 12, 31))
    job.on(MON)
    job.on(TUE)

    later = date(2027, 1, 6)
    price = 25_000.0
    job.dhan.candles[("IDX_I", 13)] += [(at(later, "09:15"), price, price, price, price, 1, 0)]
    report = job.on(later)

    assert all(one.expiry > TUE for one in job.store.unserved())
    assert any("lost" in note and "NIFTY 2026-12-29" in note for note in report.notes)


def test_what_the_fallback_does_not_hold_is_unknown_and_not_a_zero(dropped, tmp_path):
    import zstandard

    job = dropped(keep=True)
    job.on(MON)
    job.on(TUE)

    body = zstandard.ZstdDecompressor().decompress(_chain(tmp_path, TUE).read_bytes())
    ask = Ask.rolling(CALL, underlying_id=13, offset=0, day=DAY)
    assert ask.path == ROLLING
    # 101 strikes on the axis, 21 of them known: most of a frame is flagged unknown.
    assert body.count(b"\x07") < body.count(b"\x00")
    records = job.store.rolling("NSE_FNO", "NIFTY", DAY)
    known = strikes_of([r.reply.text for r in records], DAY).rows
    assert 21 <= len({strike for strike, _ in known}) < 30
