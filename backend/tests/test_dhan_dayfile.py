"""The writers against files StrategySpace's own FYERS writers made."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np
import pytest
import zstandard

from app.candles_dhan.dayfile import (
    CANDLE,
    CandleHeader,
    ChainHeader,
    DayFileError,
    HeaderInstrument,
    candles_file,
    chain_file,
    place_new,
    place_own,
    read_candles_file,
    read_chain_file,
    source_of,
)

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "dhan_candles" / "writers.json").read_text()
)
CANDLES, CHAIN = CASES


def _rows(rows) -> np.ndarray:
    return np.array([tuple(row) for row in rows], dtype=CANDLE)


def _candles_header(**changes) -> CandleHeader:
    given = CANDLES["header"] | changes
    listed = tuple(HeaderInstrument(*item) for item in given.pop("instruments"))
    return CandleHeader(**given, instruments=listed)


def _candles_file(**changes) -> bytes:
    return candles_file(_candles_header(**changes), [_rows(rows) for rows in CANDLES["rows"]])


def _chain_file(**changes) -> bytes:
    case = CHAIN | changes
    return chain_file(
        ChainHeader(**case["header"]),
        _rows(case["spot"]),
        _rows(case["vix"]),
        [_rows(rows) for rows in case["calls"]],
        case["strikes"],
        [_rows(rows) for rows in case["puts"]],
    )


def test_a_candles_file_is_byte_for_byte_what_the_fyers_writer_makes():
    assert _candles_file() == base64.b64decode(CANDLES["file"])


def test_a_chain_file_is_byte_for_byte_what_the_fyers_writer_makes():
    assert _chain_file() == base64.b64decode(CHAIN["file"])


def test_a_strike_with_no_contract_on_one_side_is_as_one_without_a_candle():
    empty = [None if not rows else _rows(rows) for rows in CHAIN["calls"]]

    data = chain_file(
        ChainHeader(**CHAIN["header"]),
        _rows(CHAIN["spot"]),
        _rows(CHAIN["vix"]),
        empty,
        CHAIN["strikes"],
        [_rows(rows) for rows in CHAIN["puts"]],
    )

    assert data == base64.b64decode(CHAIN["file"])


@pytest.mark.parametrize(
    "strikes",
    [(), (250_000, 245_000, 255_000), (0, 250_000, 255_000), (250_000, 250_000, 255_000)],
)
def test_a_strike_axis_the_reader_would_refuse_is_never_written(strikes):
    with pytest.raises(DayFileError, match="strike"):
        _chain_file(strikes=strikes)


def test_more_than_101_strikes_are_never_written():
    nothing = [[] for _ in range(102)]

    with pytest.raises(DayFileError, match="102"):
        _chain_file(strikes=[100 + n for n in range(102)], calls=nothing, puts=nothing)


def test_a_file_without_a_candle_is_never_written():
    with pytest.raises(DayFileError, match="no candle"):
        candles_file(_candles_header(), [_rows([]), _rows([])])


def test_a_candles_file_reads_back_as_it_was_written():
    header, rows = read_candles_file(base64.b64decode(CANDLES["file"]))

    assert header == _candles_header()
    assert [found.tolist() for found in rows] == [
        [tuple(row) for row in given] for given in CANDLES["rows"]
    ]


def test_a_chain_file_reads_back_as_it_was_written():
    found = read_chain_file(base64.b64decode(CHAIN["file"]))

    assert found.header == ChainHeader(**CHAIN["header"])
    assert found.strikes == tuple(CHAIN["strikes"])
    assert found.spot.tolist() == [tuple(row) for row in CHAIN["spot"]]
    for name in ("calls", "puts"):
        given = [[tuple(row) for row in rows] for rows in CHAIN[name]]
        assert [rows.tolist() for rows in getattr(found, name)] == given


def test_a_file_with_iv_and_greeks_is_read_and_says_so():
    header = _candles_header(source="fyers")
    data = bytearray(zstandard.ZstdDecompressor().decompress(_candles_file(source="fyers")))
    data[-8:] = b"\x00\x00\x00\x00\x00\x00\xf0\x3f"  # the last vega of the last frame

    found, rows = read_candles_file(zstandard.ZstdCompressor().compress(bytes(data)))

    assert found == header
    assert len(rows) == 2


@pytest.mark.parametrize("cut", [0, 3, 40, -1, -9])
def test_a_damaged_file_is_refused_and_not_half_read(cut):
    body = zstandard.ZstdDecompressor().decompress(_candles_file())
    torn = zstandard.ZstdCompressor().compress(body[:cut])

    with pytest.raises(DayFileError):
        read_candles_file(torn)
    with pytest.raises(DayFileError):
        read_candles_file(b"not zstd")
    with pytest.raises(DayFileError):
        read_candles_file(_chain_file())


def test_the_source_is_read_from_either_schema(tmp_path):
    paths = [tmp_path / "a.bin.zst", tmp_path / "b.bin.zst"]
    paths[0].write_bytes(_candles_file(source="fyers"))
    paths[1].write_bytes(_chain_file())

    assert [source_of(path) for path in paths] == ["fyers", "dhan"]


@pytest.mark.parametrize("damage", [b"", b"not zstd at all", b"\x28\xb5\x2f\xfd\x00"])
def test_the_source_of_an_unreadable_file_is_unknown(tmp_path, damage):
    path = tmp_path / "a.bin.zst"
    path.write_bytes(damage)

    assert source_of(path) is None


def test_a_new_file_never_takes_a_name_that_exists(tmp_path):
    path = tmp_path / "2026" / "2026-12-29.bin.zst"

    assert place_new(path, b"ours") is True
    assert place_new(path, b"again") is False
    assert path.read_bytes() == b"ours"
    assert [item.name for item in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("source", ["fyers", "other"])
def test_only_dhans_own_file_is_written_again(tmp_path, source):
    path = tmp_path / "2026-12-29.bin.zst"
    path.write_bytes(_candles_file(source=source))
    before = path.read_bytes()

    assert place_own(path, _candles_file()) is False
    assert path.read_bytes() == before

    path.write_bytes(_candles_file())
    assert place_own(path, b"newer") is True
    assert path.read_bytes() == b"newer"


def test_an_unreadable_file_is_not_ours_to_replace(tmp_path):
    path = tmp_path / "2026-12-29.bin.zst"
    path.write_bytes(b"damaged")

    assert place_own(path, _candles_file()) is False
    assert path.read_bytes() == b"damaged"
