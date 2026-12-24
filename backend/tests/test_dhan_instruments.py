"""Dhan's list, read into the instruments the job asks for."""

from __future__ import annotations

import io
from datetime import date

import pytest
from dhan_world import future, index, listing, option, row, stock

from app.candles_dhan.instruments import Instrument, ListError, read_list


def _read(*rows):
    return read_list(io.StringIO(listing(rows)))


def test_each_kind_carries_dhans_own_segment_and_what_its_columns_say():
    found = _read(
        index("NSE", 13, "NIFTY"),
        stock(2885, "RELIANCE"),
        future("NSE", 35001, "NIFTY", "2026-12-29"),
        option("BSE", 1103743, "SENSEX", "2027-03-25", 76000, "CE", flag="Q"),
        option("MCX", 552718, "GOLD", "2027-01-29", 98500, "PE", kind="OPTFUT", segment="M"),
    ).instruments

    assert found == (
        Instrument("NSE", "IDX_I", 13, "INDEX", "NIFTY"),
        Instrument("NSE", "NSE_EQ", 2885, "EQUITY", "RELIANCE", series="EQ"),
        Instrument("NSE", "NSE_FNO", 35001, "FUTIDX", "NIFTY", expiry=date(2026, 12, 29), flag="M"),
        Instrument(
            "BSE",
            "BSE_FNO",
            1103743,
            "OPTIDX",
            "SENSEX",
            expiry=date(2027, 3, 25),
            strike_paise=7_600_000,
            side="CE",
            flag="Q",
        ),
        Instrument(
            "MCX",
            "MCX_COMM",
            552718,
            "OPTFUT",
            "GOLD",
            expiry=date(2027, 1, 29),
            strike_paise=9_850_000,
            side="PE",
            flag="M",
        ),
    )


def test_what_the_job_does_not_ask_for_is_left_out():
    found = _read(
        row("NSE", "C", 1, "FUTCUR", "USDINR", sm_expiry_date="2026-12-29"),
        option("NSE", 2, "GOLD", "2026-12-29", 98500, "CE", kind="OPTFUT", segment="M"),
        future("NSE", 3, "011NSETEST", "2036-11-27", kind="FUTSTK"),
        stock(4, "0GS2030", series="GS", kind="DBT"),
        stock(5, "NIFTYBEES", kind="ETF"),
        stock(6, "MCL", exchange="BSE"),
        stock(7, "EMBASSY", series="RR", kind="REIT"),
        stock(8, "INDIGRID", series="IV", kind="InvITU"),
    )

    assert [item.name for item in found.instruments] == ["EMBASSY", "INDIGRID"]
    assert found.refused == ()


def test_a_share_dhan_has_not_typed_yet_is_kept():
    """BOSCHLTD on 2026-12-25, two days after its corporate action changed its ISIN."""
    found = _read(
        stock(2181, "BOSCHLTD", kind="Other") | {"ISIN": "INE323A01034"},
        stock(767563, "WCART-RE", series="ST", kind="Other") | {"ISIN": "INE0Q9620016"},
        stock(14747, "011NSETEST", kind="Other") | {"ISIN": "DUMMYSAN005"},
        stock(12863, "V1", kind="Other") | {"ISIN": "DUMMYSAN004"},
        stock(99, "SGB", series="GB", kind="Other") | {"ISIN": "IN0020230184"},
        stock(98, "BOND", series="N0", kind="Other") | {"ISIN": "INE001A07RX1"},
    )

    assert [item.name for item in found.instruments] == ["BOSCHLTD", "WCART-RE"]


@pytest.mark.parametrize(
    "bad",
    [
        option("NSE", 9, "NIFTY", "someday", 25000, "CE"),
        option("NSE", 9, "NIFTY", "2026-12-29", 25000, "XX"),
        option("NSE", 9, "NIFTY", "2026-12-29", 0, "CE"),
        option("NSE", 9, "NIFTY", "2026-12-29", 25000.005, "CE"),
        option("NSE", "x9", "NIFTY", "2026-12-29", 25000, "CE"),
        future("NSE", 9, "NIFTY", ""),
        stock(9, ""),
        stock(9, "ODD", series="NA"),
    ],
)
def test_a_row_that_cannot_be_named_is_refused_and_the_rest_is_read(bad):
    found = _read(bad, index("NSE", 13, "NIFTY"))

    assert [item.name for item in found.instruments] == ["NIFTY"]
    assert len(found.refused) == 1


def test_two_rows_with_one_identity_are_an_error_and_not_a_guess():
    twice = [option("NSE", 9, "NIFTY", "2026-12-29", strike, "CE") for strike in (25000, 25050)]

    found = _read(*twice)

    assert len(found.instruments) == 1
    assert "9" in found.refused[0]


@pytest.mark.parametrize(
    "text", ["", "<html>busy</html>\n", "EXCH_ID,SEGMENT\nNSE,D\n", listing([])]
)
def test_something_that_is_not_the_list_is_refused_whole(text):
    with pytest.raises(ListError):
        read_list(io.StringIO(text))
