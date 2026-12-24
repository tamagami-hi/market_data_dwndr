"""Dhan's trial files against FYERS' of the same day: every open question has an answer."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

import dhan_tree as market
import numpy as np
import pytest

from app.candles_dhan.compare import compare
from app.candles_dhan.dayfile import (
    CandleHeader,
    candles_file,
    read_candles_file,
    read_chain_file,
)

FIXTURE = Path(__file__).parent / "fixtures" / "dhan_candles" / "tree.json.gz"
DAY = market.DAYS[1]
CASH = f"1MIN/EQUITY/NSE/2026/{DAY}.bin.zst"
NIFTY = f"1MIN/INDEX/NSE/NIFTY/2026/{DAY}.bin.zst"


@pytest.fixture
def sides(tmp_path):
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    for path, data in json.loads(gzip.decompress(FIXTURE.read_bytes())).items():
        for root in (ours, theirs):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(base64.b64decode(data))
    return ours, theirs


def _change(root: Path, name: str, how) -> None:
    """Rewrite one ``candles`` file with ``how(symbol, rows) -> rows``."""
    header, rows = read_candles_file((root / name).read_bytes())
    changed = [
        (item, how(item.symbol, found.copy()))
        for item, found in zip(header.instruments, rows, strict=True)
    ]
    kept = [(item, found) for item, found in changed if len(found)]
    new = CandleHeader(
        header.period,
        header.segment,
        header.exchange,
        header.name,
        header.source,
        tuple(item for item, _ in kept),
    )
    (root / name).write_bytes(candles_file(new, [found for _, found in kept]))


def test_the_same_day_from_both_sides_agrees_in_everything(sides):
    found = compare(*sides, DAY)

    for folder in ("INDEX", "CHAIN", "FUTURES", "EQUITY", "EXPIRY", "FNO"):
        tally = found.folders[folder]
        assert tally.minutes > 0
        assert tally.minutes == tally.same_prices == tally.same_volume == tally.same_oi
        assert (tally.only_ours, tally.only_theirs) == (0, 0)
    assert found.shifted is False
    assert found.levels == {}
    assert "agree" in found.text()


def test_a_price_a_volume_and_an_open_interest_that_differ_are_counted_apart(sides):
    name = f"1MIN/FUTURES/NSE/NIFTY/2026/{DAY}.bin.zst"

    def change(symbol, rows):
        if symbol.endswith("DECFUT"):
            rows["close"][0] += 5
            rows["volume"][1] += 1
            rows["oi"][2] += 1
        return rows

    _change(sides[0], name, change)

    tally = compare(*sides, DAY).folders["FUTURES"]

    wrong = (tally.minutes - n for n in (tally.same_prices, tally.same_volume, tally.same_oi))
    assert list(wrong) == [1, 1, 1]


def test_minutes_on_one_side_alone_are_counted_and_those_without_a_trade_named(sides):
    def quiet_minutes_only_at_fyers(symbol, rows):
        return rows[rows["volume"] > 0] if symbol == "NSE:IDEA-EQ" else rows

    _change(sides[0], CASH, quiet_minutes_only_at_fyers)

    tally = compare(*sides, DAY).folders["EQUITY"]

    assert (tally.only_theirs, tally.only_theirs_quiet, tally.only_ours) == (1, 1, 0)


def test_stamps_at_a_candles_end_are_recognised(sides):
    def shift(symbol, rows):
        rows["stamp"] += 60
        return rows

    _change(sides[0], NIFTY, shift)

    found = compare(*sides, DAY)

    assert found.shifted is True
    assert "end" in found.text()


def test_a_stock_at_another_price_level_is_named_with_its_ratio(sides):
    """A split one source has worked in and the other has not, or an index misnamed."""

    def halve(symbol, rows):
        if symbol == "NSE:M&M-EQ":
            for name in ("open", "high", "low", "close"):
                rows[name] //= 2
        return rows

    _change(sides[0], CASH, halve)

    found = compare(*sides, DAY)

    assert list(found.levels) == ["NSE:M&M-EQ"]
    assert found.levels["NSE:M&M-EQ"] == pytest.approx(0.5, abs=0.01)
    assert "NSE:M&M-EQ" in found.text()


def test_files_and_instruments_on_one_side_alone_are_named(sides):
    (sides[0] / NIFTY).unlink()
    _change(sides[1], CASH, lambda s, rows: rows[:0] if s == "NSE:IDEA-EQ" else rows)

    found = compare(*sides, DAY)

    assert found.files_only_theirs == ["INDEX NSE NIFTY 2026 2026-12-29"]
    assert found.folders["EQUITY"].instruments_only_ours == 1


def test_another_axis_of_strikes_is_counted(sides):
    from app.candles_dhan.dayfile import ChainHeader, chain_file

    name = f"1MIN/CHAIN/BSE/SENSEX/2026/{DAY}.bin.zst"
    chain = read_chain_file((sides[0] / name).read_bytes())
    data = chain_file(
        ChainHeader(**vars(chain.header)),
        chain.spot,
        chain.vix,
        chain.calls[1:],
        chain.strikes[1:],
        chain.puts[1:],
    )
    (sides[0] / name).write_bytes(data)

    assert compare(*sides, DAY).chains_with_other_strikes == ["CHAIN BSE SENSEX 2026 2026-12-29"]


def test_an_unknown_value_on_one_side_is_neither_the_same_nor_different(sides):
    name = f"1MIN/FUTURES/NSE/NIFTY/2026/{DAY}.bin.zst"

    def forget_oi(symbol, rows):
        rows["flags"] &= 3
        rows["oi"] = 0
        return rows

    _change(sides[0], name, forget_oi)

    tally = compare(*sides, DAY).folders["FUTURES"]

    assert tally.same_oi < tally.minutes
    assert tally.oi_only_theirs > 0


def test_a_day_without_a_file_on_either_side_says_so(tmp_path):
    text = compare(tmp_path / "a", tmp_path / "b", DAY).text()

    assert "nothing to compare" in text


def test_numbers_are_plain(sides):
    found = compare(*sides, DAY)

    assert all(isinstance(v, int) for t in found.folders.values() for v in vars(t).values())
    assert not isinstance(found.folders["INDEX"].minutes, np.integer)
