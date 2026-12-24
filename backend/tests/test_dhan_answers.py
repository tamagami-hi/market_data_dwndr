"""Dhan's parallel lists, read into candles; what is odd is left out and counted."""

from __future__ import annotations

import json

import numpy as np
import pytest
from dhan_world import answer, at

from app.candles_dhan.answers import AnswerError, read_candles

T = [at("2026-12-29", clock) for clock in ("09:15", "09:16", "09:17")]


def _read(body, *, oi=True):
    return read_candles(json.dumps(body), has_oi=oi)


def test_prices_become_paise_and_every_value_known_is_flagged():
    found = _read(answer([(T[0], 101.05, 102.0, 100.95, 101.5, 75, 1200)]))

    assert found.rows.tolist() == [(T[0], 7, 10_105, 10_200, 10_095, 10_150, 75, 1200)]
    assert found.odd == {}


def test_open_interest_of_a_stock_or_index_is_unknown_and_not_the_zero_dhan_sends():
    found = _read(answer([(T[0], 1.0, 1.0, 1.0, 1.0, 75, 0)]), oi=False)

    assert found.rows.tolist() == [(T[0], 3, 100, 100, 100, 100, 75, 0)]


@pytest.mark.parametrize("body", [{}, {"open_interest": []}, {"open_interest": None}])
def test_a_missing_open_interest_is_unknown(body):
    given = answer([(T[0], 1.0, 1.0, 1.0, 1.0, 75)], oi=False) | body

    [row] = _read(given).rows.tolist()

    assert (row[1], row[7]) == (3, 0)


@pytest.mark.parametrize("value", [None, -1, 2.5, "7"])
def test_a_volume_or_open_interest_that_is_no_count_is_unknown(value):
    given = answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5)]) | {"volume": [value]}

    [row] = _read(given).rows.tolist()

    assert (row[1], row[6]) == (5, 0)


@pytest.mark.parametrize("price", [None, 100.123, "100", True, -1.0, float("1e30")])
def test_a_price_that_is_not_whole_paise_leaves_its_candle_out(price):
    given = answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5), (T[1], 2.0, 2.0, 2.0, 2.0, 5, 5)])
    given["high"][0] = price

    found = _read(given)

    assert found.rows["stamp"].tolist() == [T[1]]
    assert found.odd == {"price": 1}


@pytest.mark.parametrize("stamp", [T[0] + 30, 0, -60, None, "now", 1.5])
def test_a_stamp_off_the_minute_leaves_its_candle_out(stamp):
    given = answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5), (T[1], 2.0, 2.0, 2.0, 2.0, 5, 5)])
    given["timestamp"][0] = stamp

    found = _read(given)

    assert found.rows["stamp"].tolist() == [T[1]]
    assert found.odd == {"stamp": 1}


def test_a_stamp_written_as_a_decimal_is_the_same_minute():
    given = answer([(float(T[0]), 1.0, 1.0, 1.0, 1.0, 5, 5)])

    assert _read(given).rows["stamp"].tolist() == [T[0]]


def test_candles_come_out_in_order_and_once_each():
    given = answer([(T[1], *[2.0] * 4, 2), (T[0], *[1.0] * 4, 1), (T[1], *[9.0] * 4, 9)])

    found = _read(given)

    assert found.rows["stamp"].tolist() == [T[0], T[1]]
    assert found.rows["open"].tolist() == [100, 200]
    assert found.odd == {"repeated": 1}


def test_an_empty_answer_is_no_candles():
    assert len(_read({"timestamp": [], "open": []}).rows) == 0
    assert len(_read(answer([])).rows) == 0


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"open": [1.0]},
        answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5)]) | {"close": []},
        {k: v for k, v in answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5)]).items() if k != "low"},
        answer([(T[0], 1.0, 1.0, 1.0, 1.0, 5, 5)]) | {"timestamp": "today"},
    ],
)
def test_lists_that_do_not_belong_together_are_refused_whole(body):
    with pytest.raises(AnswerError):
        _read(body)


def test_text_that_is_not_json_is_refused():
    with pytest.raises(AnswerError):
        read_candles("<html>", has_oi=True)


def test_every_paisa_up_to_a_lakh_survives_the_way_through_json():
    paise = np.arange(5, 10_000_000, 9_973)
    rows = [(T[0] + 60 * n, *[int(p) / 100] * 4, 1, 1) for n, p in enumerate(paise)]

    found = _read(answer(rows))

    assert found.rows["close"].tolist() == paise.tolist()
