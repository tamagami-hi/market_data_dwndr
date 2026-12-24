"""Names built by rule, and the one table for the indices."""

from __future__ import annotations

from datetime import date

import pytest

from app.candles_dhan.instruments import Instrument
from app.candles_dhan.names import (
    VIX,
    IndexName,
    cash_symbol,
    folder_name,
    future_symbol,
    index_names,
    option_symbol,
    spot_index,
)


@pytest.mark.parametrize(
    ("name", "folder"),
    [("NIFTY", "NIFTY"), ("M&M", "M_M"), ("BAJAJ-AUTO", "BAJAJ-AUTO"), ("SME IPO", "SME_IPO")],
)
def test_a_folder_name_keeps_only_safe_characters(name, folder):
    assert folder_name(name) == folder


def test_a_stock_is_its_name_and_series():
    item = Instrument("NSE", "NSE_EQ", 2031, "EQUITY", "M&M", series="EQ")

    assert cash_symbol(item) == "NSE:M&M-EQ"


@pytest.mark.parametrize(
    ("exchange", "name", "expiry", "symbol"),
    [
        ("NSE", "NIFTY", date(2026, 12, 29), "NSE:NIFTY26DECFUT"),
        ("BSE", "SENSEX", date(2027, 1, 28), "BSE:SENSEX27JANFUT"),
        ("NSE", "M&M", date(2027, 2, 23), "NSE:M&M27FEBFUT"),
        ("MCX", "CRUDEOIL", date(2027, 1, 19), "MCX:CRUDEOIL27JANFUT"),
    ],
)
def test_a_future_is_its_name_and_month(exchange, name, expiry, symbol):
    assert future_symbol(exchange, name, expiry) == symbol


@pytest.mark.parametrize(
    ("exchange", "name", "expiry", "strike", "side", "monthly", "symbol"),
    [
        ("NSE", "NIFTY", date(2026, 12, 8), 2_205_000, "CE", False, "NSE:NIFTY26D0822050CE"),
        ("NSE", "NIFTY", date(2026, 12, 29), 2_540_000, "PE", True, "NSE:NIFTY26DEC25400PE"),
        ("BSE", "SENSEX", date(2027, 1, 7), 8_280_000, "CE", False, "BSE:SENSEX2710782800CE"),
        ("NSE", "X", date(2027, 10, 5), 100, "CE", False, "NSE:X27O051CE"),
        ("NSE", "X", date(2027, 11, 5), 100, "CE", False, "NSE:X27N051CE"),
        ("NSE", "IDEA", date(2026, 12, 29), 750, "PE", True, "NSE:IDEA26DEC7.5PE"),
        ("NSE", "TATASTEEL", date(2026, 12, 29), 16_250, "CE", True, "NSE:TATASTEEL26DEC162.5CE"),
        ("NSE", "X", date(2026, 12, 29), 12_345, "CE", True, "NSE:X26DEC123.45CE"),
    ],
)
def test_an_option_is_its_name_date_strike_and_side(
    exchange, name, expiry, strike, side, monthly, symbol
):
    assert option_symbol(exchange, name, expiry, strike, side, monthly=monthly) == symbol


def test_the_index_table_is_whole():
    table = index_names()

    assert len(table) == 166
    assert table[("NSE", "NIFTY")] == IndexName("NIFTY", "NSE:NIFTY50-INDEX")
    assert table[("NSE", "INDIA VIX")] == IndexName("INDIAVIX", VIX)
    assert len({(exchange, item.name) for (exchange, _), item in table.items()}) == len(table)
    assert all(item.symbol.startswith(f"{key[0]}:") for key, item in table.items())


@pytest.mark.parametrize(
    ("exchange", "underlying", "dhan_name"),
    [
        ("NSE", "NIFTY", "NIFTY"),
        ("NSE", "BANKNIFTY", "BANKNIFTY"),
        ("BSE", "SENSEX", "SENSEX"),
        ("BSE", "SENSEX50", "SNSX50"),
    ],
)
def test_an_index_with_options_finds_its_spot(exchange, underlying, dhan_name):
    assert spot_index(exchange, underlying) == dhan_name
    assert (exchange, dhan_name) in index_names()
