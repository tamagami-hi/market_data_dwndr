"""The two day-file schemas StrategySpace reads: ``candles`` v2 and ``candle-chain`` v1.

A file is one zstd stream (level 17, checksum on) of ``[u32 length][payload]`` records: a
header, then one frame for each minute in which anything has a candle. Every frame of a
file has the same size, so the frames are one numpy array over the file's own buffer.

The bytes equal those of StrategySpace's ``tools/fyers`` (``candles.py``, ``chainfile.py``)
for the same candles; ``tests/fixtures/dhan_candles`` holds files it made.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np
import zstandard

from app.candles_dhan.files import PARTIAL

TIMEFRAME = "1MIN"
SOURCE = "dhan"
SUFFIX = ".bin.zst"
ZSTD_LEVEL = 17
MAX_STRIKES = 101
CANDLES_SCHEMA, CANDLES_VERSION = "candles", 2
CHAIN_SCHEMA, CHAIN_VERSION = "candle-chain", 1
TAG_HEADER, TAG_DATA = 0, 1

FLAG_PRESENT, FLAG_VOLUME, FLAG_OI = 1, 2, 4
SPOT_FLAGS = FLAG_PRESENT | FLAG_VOLUME

PRICES = ("open", "high", "low", "close")
# Dhan's candle endpoint gives none of these: their flags stay off and their values 0.
_GREEKS = ("iv", "delta", "gamma", "theta", "vega")

# One candle: its start in epoch seconds, what is known of it, prices in paise.
CANDLE = np.dtype(
    [
        ("stamp", "<i8"),
        ("flags", "u1"),
        *((name, "<i8") for name in PRICES),
        ("volume", "<u8"),
        ("oi", "<u8"),
    ]
)
NO_CANDLES = np.empty(0, CANDLE)
_COLUMNS = (("flags", "u1"), *((p, "<i8") for p in PRICES), ("volume", "<u8"), ("oi", "<u8"))

_U32, _U64, _I64 = struct.Struct("<I"), struct.Struct("<Q"), struct.Struct("<q")
_HEAD_BYTES = 4_096


class DayFileError(Exception):
    """What was asked for is not a file the reader accepts."""


@dataclass(frozen=True)
class HeaderInstrument:
    symbol: str
    kind: str
    expiry: str = ""
    strike_paise: int = 0
    side: str = ""


@dataclass(frozen=True)
class CandleHeader:
    period: str
    segment: str
    exchange: str
    name: str
    source: str
    instruments: tuple[HeaderInstrument, ...]


@dataclass(frozen=True)
class ChainHeader:
    trading_date: str
    exchange: str
    underlying: str
    expiry_date: str
    source: str
    spot_symbol: str
    vix_symbol: str
    atm_strike_paise: int


def candles_file(header: CandleHeader, rows: Sequence[np.ndarray]) -> bytes:
    """``rows[i]`` are the candles of ``header.instruments[i]``, ascending and unique."""
    stamps = _minutes(rows)
    frame = np.dtype([*_FRAME_HEAD, *_columns("", len(rows))])
    body, frames = _body(_candles_header(header), frame, stamps)
    _fill(frames, "", rows, stamps)
    return _compress(body)


def chain_file(
    header: ChainHeader,
    spot: np.ndarray,
    vix: np.ndarray,
    calls: Sequence[np.ndarray | None],
    strikes: Sequence[int],
    puts: Sequence[np.ndarray | None],
) -> bytes:
    """``calls[i]`` and ``puts[i]`` are the candles at ``strikes[i]``, if it has any."""
    _check_axis(strikes)
    sides = [[NO_CANDLES if r is None else r for r in side] for side in (calls, puts)]
    stamps = _minutes([spot, vix, *sides[0], *sides[1]])
    width = len(strikes)
    frame = np.dtype(
        [
            *_FRAME_HEAD,
            *_spot_columns("spot_"),
            *_spot_columns("vix_"),
            *_columns("calls_", width),
            ("strikes_n", "<u8"),
            ("strikes", "<i8", (width,)),
            *_columns("puts_", width),
        ]
    )
    body, frames = _body(_chain_header(header), frame, stamps)
    _fill_spot(frames, "spot_", spot, stamps)
    _fill_spot(frames, "vix_", vix, stamps)
    _fill(frames, "calls_", sides[0], stamps)
    frames["strikes_n"] = width
    frames["strikes"] = np.asarray(strikes, dtype="<i8")
    _fill(frames, "puts_", sides[1], stamps)
    return _compress(body)


def source_of(path: Path) -> str | None:
    """Who wrote the file, from its own header; ``None`` when that cannot be read."""
    try:
        with path.open("rb") as handle:
            head = zstandard.ZstdDecompressor().stream_reader(handle).read(_HEAD_BYTES)
        texts, at = [], _U32.size
        tag, _ = struct.unpack_from("<II", head, at)
        at += 2 * _U32.size
        # Both schemas: name, timeframe, day, four more texts, and the source among them.
        for _ in range(7):
            (size,) = _U64.unpack_from(head, at)
            text = head[at + _U64.size : at + _U64.size + size]
            texts.append(text.decode("utf-8"))
            at += _U64.size + size
    except (OSError, struct.error, UnicodeDecodeError, zstandard.ZstdError):
        return None
    schemas = (CANDLES_SCHEMA, CHAIN_SCHEMA)
    return texts[6] if tag == TAG_HEADER and texts[0] in schemas and at <= len(head) else None


def place_new(path: Path, data: bytes) -> bool:
    """Write ``path`` unless it exists. The name is taken in one step, or not at all."""
    partial = _written_beside(path, data)
    try:
        os.link(partial, path)
    except FileExistsError:
        return False
    finally:
        partial.unlink()
    return True


def place_own(path: Path, data: bytes) -> bool:
    """Replace ``path`` only if its own header says Dhan wrote it."""
    if source_of(path) != SOURCE:
        return False
    os.replace(_written_beside(path, data), path)
    return True


def _written_beside(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{SOURCE}{PARTIAL}")
    with partial.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return partial


_FRAME_HEAD = (("size", "<u4"), ("tag", "<u4"), ("stamp", "<u8"), ("sequence", "<u8"))


def _columns(prefix: str, width: int) -> list[tuple]:
    """An instrument block: each column is a count and one value for each instrument."""
    greeks = [(name, "<f8") for name in _GREEKS]
    found: list[tuple] = []
    for name, code in (*_COLUMNS, *greeks):
        found += [(f"{prefix}{name}_n", "<u8"), (f"{prefix}{name}", code, (width,))]
    return found


def _spot_columns(prefix: str) -> list[tuple]:
    return [(f"{prefix}{name}", code) for name, code in _COLUMNS if name != "oi"]


def _minutes(rows: Sequence[np.ndarray]) -> np.ndarray:
    held = [item["stamp"] for item in rows if len(item)]
    if not held:
        raise DayFileError("there is no candle to write")
    return np.unique(np.concatenate(held))


def _body(header: bytes, frame: np.dtype, stamps: np.ndarray) -> tuple[bytearray, np.ndarray]:
    """The whole file's bytes, and its frames as an array over them, still all zero."""
    head = _U32.pack(len(header)) + header
    body = bytearray(len(head) + len(stamps) * frame.itemsize)
    body[: len(head)] = head
    frames = np.frombuffer(body, dtype=frame, offset=len(head))
    frames["size"] = frame.itemsize - _U32.size
    frames["tag"] = TAG_DATA
    frames["stamp"] = stamps * 1_000
    frames["sequence"] = np.arange(len(stamps))
    return body, frames


def _fill(frames: np.ndarray, prefix: str, rows: Sequence[np.ndarray], stamps: np.ndarray) -> None:
    for name in (*(name for name, _ in _COLUMNS), *_GREEKS):
        frames[f"{prefix}{name}_n"] = len(rows)
    for place, item in enumerate(rows):
        at = np.searchsorted(stamps, item["stamp"])
        for name, _ in _COLUMNS:
            frames[f"{prefix}{name}"][at, place] = item[name]


def _fill_spot(frames: np.ndarray, prefix: str, rows: np.ndarray, stamps: np.ndarray) -> None:
    at = np.searchsorted(stamps, rows["stamp"])
    for name, _ in _COLUMNS:
        if name != "oi":
            frames[f"{prefix}{name}"][at] = rows[name]
    frames[f"{prefix}flags"][at] = rows["flags"] & SPOT_FLAGS


def _compress(body: bytearray) -> bytes:
    return zstandard.ZstdCompressor(level=ZSTD_LEVEL, write_checksum=True).compress(body)


def _check_axis(strikes: Sequence[int]) -> None:
    if not strikes or strikes[0] <= 0 or any(b <= a for a, b in pairwise(strikes)):
        raise DayFileError("the strikes are not a positive, ascending axis")
    if len(strikes) > MAX_STRIKES:
        raise DayFileError(f"{len(strikes)} strikes are above the {MAX_STRIKES} a chain holds")


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return _U64.pack(len(raw)) + raw


def _candles_header(header: CandleHeader) -> bytes:
    texts = (CANDLES_SCHEMA, TIMEFRAME, header.period, header.segment)
    texts += (header.exchange, header.name, header.source)
    out = _U32.pack(TAG_HEADER) + _U32.pack(CANDLES_VERSION) + b"".join(map(_text, texts))
    out += _U64.pack(len(header.instruments))
    return out + b"".join(
        _text(item.symbol)
        + _text(item.kind)
        + _text(item.expiry)
        + _I64.pack(item.strike_paise)
        + _text(item.side)
        for item in header.instruments
    )


def _chain_header(header: ChainHeader) -> bytes:
    texts = (CHAIN_SCHEMA, TIMEFRAME, header.trading_date, header.exchange, header.underlying)
    texts += (header.expiry_date, header.source, header.spot_symbol, header.vix_symbol)
    out = _U32.pack(TAG_HEADER) + _U32.pack(CHAIN_VERSION) + b"".join(map(_text, texts))
    return out + _I64.pack(header.atm_strike_paise)
