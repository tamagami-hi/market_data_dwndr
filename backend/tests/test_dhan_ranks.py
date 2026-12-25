"""Whose candles Dhan gives for a live future before the last expiry."""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pytest
from dhan_world import answer, at, future, index, listing

from app.candles_dhan.client import Ask, Reply
from app.candles_dhan.dayfile import CANDLE, CandleHeader, HeaderInstrument, candles_file
from app.candles_dhan.ranks import SAME, Ranks, _same_share, whose_candles
from app.candles_dhan.shelf import Shelf
from app.candles_dhan.store import Store

ASKED = date(2026, 12, 25)
SEP, OCT, NOV = date(2026, 9, 29), date(2026, 10, 27), date(2026, 11, 24)
DEC, JAN, FEB = date(2026, 12, 29), date(2027, 1, 25), date(2027, 2, 23)
MONTHS = (SEP, OCT, NOV, DEC, JAN, FEB)
DAYS = (date(2026, 10, 15), date(2026, 11, 2), date(2026, 11, 24), date(2026, 12, 1))
MINUTES = 20
IDS = {DEC: 71, JAN: 72, FEB: 73}


def _own(expiry: date, day: date, minutes=MINUTES) -> list[tuple]:
    """A contract's own candles: its month sets its price and its volume."""
    base, step = 100.0 + expiry.month, 3 * expiry.month + expiry.year
    return [
        (at(day, "10:00") + 60 * n, *[base + n % 5] * 4, 100 * (n * step % 17 + 1), 5)
        for n in range(minutes)
    ]


def _lived(expiry: date, day: date) -> bool:
    """NSE lists three months at a time."""
    born = MONTHS.index(expiry) - 3
    return day <= expiry and (born < 0 or day > MONTHS[born])


def _by_contract(expiry, day):
    return _own(expiry, day) if _lived(expiry, day) else []


def _by_place(expiry, day):
    """FYERS' way: the place a contract has today gives the contract of that place then."""
    place = [m for m in MONTHS if m >= ASKED].index(expiry)
    return _own([m for m in MONTHS if m >= day][place], day)


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "trial") as opened:
        rows = [index("NSE", 13, "NIFTY")]
        rows += [future("NSE", i, "NIFTY", str(e)) for e, i in IDS.items()]
        rows += [future("MCX", 90, "GOLD", "2027-02-05", kind="FUTCOM", segment="M")]
        opened.save_list(ASKED, listing(rows).encode())
        yield opened


def _dhan_says(store, tells):
    for item in store.instruments(ASKED):
        if item.expiry is not None:
            tell = tells if item.exchange == "NSE" else _own
            rows = [r for day in DAYS for r in tell(item.expiry, day)]
            ask = Ask.candles(item, DAYS[0], ASKED)
            reply = Reply(json.dumps(answer(rows)))
            store.keep(ask, reply, session=ASKED, asked_at=1, whole=True)


def _fyers_wrote(root, minutes=MINUTES):
    """Its files: the expired contracts' own candles, and copies for the live ones."""
    shelf = Shelf(root, source="fyers")
    for day in DAYS:
        entries, held = [], []
        for expiry in (m for m in MONTHS if day <= m <= DEC):
            rows = np.zeros(minutes, CANDLE)
            told = _own(expiry, day) if expiry < ASKED else _by_place(expiry, day)
            for n, (stamp, o, _, _, c, volume, oi) in enumerate(told[:minutes]):
                rows[n] = (stamp, 7, *[round(o * 100)] * 3, round(c * 100), volume, oi)
            symbol = f"NSE:NIFTY{expiry:%y%b}FUT".upper()
            entries.append(HeaderInstrument(symbol, "future", f"{expiry}"))
            held.append(rows)
        header = CandleHeader(f"{day}", "FUTURES", "NSE", "NIFTY", "fyers", tuple(entries))
        shelf.put(shelf.path("FUTURES", "NSE", "NIFTY", day), candles_file(header, held))


def test_contracts_that_keep_their_own_candles_are_recognised(store, tmp_path):
    _dhan_says(store, _by_contract)
    _fyers_wrote(tmp_path / "ohlc")

    found = whose_candles(store, tmp_path / "ohlc")

    # December on three days to the last expiry, January on the two after October's.
    assert found.count("no expired one's") == 5
    assert found.count("another contract's") == found.count("before it was listed") == 0
    assert "its own candles, which FYERS cannot" in found.text()
    assert "2 contracts" in found.text()


def test_a_history_by_place_in_the_row_is_recognised_and_warned_of(store, tmp_path):
    _dhan_says(store, _by_place)
    _fyers_wrote(tmp_path / "ohlc")

    found = whose_candles(store, tmp_path / "ohlc")

    # December: October's, then November's twice. January: November's once.
    assert found.count("another contract's") == 4
    assert found.count("before it was listed") == 3
    text = found.text()
    assert "BY PLACE IN THE ROW" in text and "Do not set DHAN_CANDLES_FROM" in text
    assert "NSE NIFTY 2026-12-29 holds NSE:NIFTY26OCTFUT on 2026-10-15" in text


def test_days_after_the_last_expiry_are_not_judged(store, tmp_path):
    _dhan_says(store, lambda expiry, day: _own(expiry, day) if day > NOV else [])
    _fyers_wrote(tmp_path / "ohlc")

    assert "no candle for those days" in whose_candles(store, tmp_path / "ohlc").text()


def test_a_few_minutes_are_no_ground_for_a_verdict(store, tmp_path):
    _dhan_says(store, _by_contract)
    _fyers_wrote(tmp_path / "ohlc", minutes=5)

    found = whose_candles(store, tmp_path / "ohlc")

    assert found.count("too few minutes") == 5
    assert "tells nothing yet" in found.text()


def test_a_line_without_files_to_compare_with_is_named(store, tmp_path):
    _dhan_says(store, _by_contract)

    text = whose_candles(store, tmp_path / "ohlc").text()

    assert "MCX GOLD" in text and "NSE NIFTY" in text
    assert "no expired contract" in text


def test_the_same_prices_with_other_trades_are_not_the_same_candles(store, tmp_path):
    def same_prices(expiry, day):
        near = _own(next(m for m in MONTHS if m >= day), day)
        mine = _by_contract(expiry, day)
        return [(*n[:5], *m[5:]) for n, m in zip(near, mine, strict=False)]

    _dhan_says(store, same_prices)
    _fyers_wrote(tmp_path / "ohlc")

    assert whose_candles(store, tmp_path / "ohlc").count("another contract's") == 0


def test_another_contracts_candles_are_recognised_after_a_split_was_worked_in(store, tmp_path):
    """As TECHM's in FYERS' files of October: half the price, twice the volume."""

    def halved(expiry, day):
        return [
            (stamp, *[price / 2 for price in prices], 2 * volume, oi)
            for stamp, *prices, volume, oi in _by_place(expiry, day)
        ]

    _dhan_says(store, halved)
    _fyers_wrote(tmp_path / "ohlc")

    assert whose_candles(store, tmp_path / "ohlc").count("another contract's") == 4


def test_a_later_month_alone_proves_nothing(store, tmp_path):
    """January's place in November was December's, which still lives: no file shows it."""
    _dhan_says(store, lambda expiry, day: _by_place(expiry, day) if expiry == JAN else [])
    _fyers_wrote(tmp_path / "ohlc")

    found = whose_candles(store, tmp_path / "ohlc")
    assert found.count("another contract's") == 1  # October's day still shows it

    found.days["NSE NIFTY", date(2027, 1, 1)]["another contract's"] = 0
    found.days["NSE NIFTY", date(2026, 12, 1)]["too few minutes"] = 2
    assert "tells nothing yet" in found.text()


def test_without_days_on_which_both_must_agree_nothing_is_proven(store, tmp_path):
    """Two brokers can count trades differently: then no copy would be recognised either."""

    def counted_otherwise(expiry, day):
        return [
            (*row[:5], round(row[5] * (1 + 0.05 * (n % 3))), row[6])
            for n, row in enumerate(_by_place(expiry, day) if _lived(expiry, day) else [])
        ]

    _dhan_says(store, counted_otherwise)
    _fyers_wrote(tmp_path / "ohlc")

    text = whose_candles(store, tmp_path / "ohlc").text()

    assert "its own candles" not in text
    assert "tells nothing" in text and "agree on 0 of 1" in text


def _candles(closes, volumes) -> np.ndarray:
    rows = np.zeros(len(volumes), CANDLE)
    rows["stamp"] = [at(DAYS[1], "18:00") + 60 * n for n in range(len(volumes))]
    rows["close"], rows["volume"] = closes, volumes
    return rows


def test_a_contract_that_hardly_trades_is_not_taken_for_a_busy_one():
    """GOLD on the evening of Diwali: February's single lots, in 18 of an hour's 62 minutes,
    beside December's 2 to 14. The prices of the two move together."""
    prices = np.array([12_600_000 + 1_000 * (n % 7) for n in range(62)])
    busy = [2 + n * 5 % 13 for n in range(62)]
    thin = [int(n % 7 in (0, 3)) for n in range(62)]

    share = _same_share(_candles(prices * 1.0213, thin), _candles(prices, busy))

    assert sum(thin) == 18
    assert share < SAME / 2


def test_a_thin_contract_is_still_recognised_as_itself():
    thin = [int(n % 7 in (0, 3)) * (1 + n % 2) for n in range(62)]

    assert _same_share(_candles(12_600_000, thin), _candles(12_600_000, thin)) == 1


def test_a_split_that_leaves_no_whole_lots_does_not_hide_a_copy():
    """One share for twenty, worked in the other way round: 25 shares are written as 1."""
    lots = [25 * (1 + n * 7 % 9) for n in range(62)]
    twentieth = [round(volume / 20) for volume in lots]

    assert _same_share(_candles(5_525_000, twentieth), _candles(276_250, lots)) >= SAME


def test_an_underlying_whose_trades_cannot_be_compared_does_not_speak_for_the_others():
    found = Ranks(has_looked=True)
    for line, agreed in (("MCX GOLD", 34), ("NSE RELIANCE", 23)):
        found.days[line, date(2027, 2, 1)]["no expired one's"] = 30
        found.compared[line], found.agreed[line] = 34, agreed

    text = found.text()

    assert "its own candles, which FYERS cannot" in text
    assert "Seen on MCX GOLD (34 of 34 days)." in text
    assert "Not told for NSE RELIANCE (23 of 34 days)" in text
    assert "agree on 57 of 68 days" in text
