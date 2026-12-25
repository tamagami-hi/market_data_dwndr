"""The two day-file schemas StrategySpace reads: ``candles`` v2 and ``candle-chain`` v1.

A file is one zstd stream (checksum on) of ``[u32 length][payload]`` records: a
header, then one frame for each minute in which anything has a candle. Every frame of a
file has the same size, so the frames are one numpy array over the file's own buffer.

The bytes equal those of StrategySpace's ``tools/fyers`` (``candles.py``, ``chainfile.py``)
for the same candles; ``tests/fixtures/dhan_candles`` holds files it made.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import zstandard

from app.candles_dhan.files import sync_folder, write_beside

TIMEFRAME = "1MIN"
SOURCE = "dhan"
# A file of FYERS that gained futures of Dhan's (``with_more``).
MIXED = "fyers+dhan"
SUFFIX = ".bin.zst"
ZSTD_LEVEL = 17
# The wide files and MCX's: 17 takes fifteen times as long there and saves 6 to 9%.
WIDE_LEVEL = 9
WIDE, MCX = "FNO", "MCX"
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
_CANDLE_COLUMNS = (*(name for name, _ in _COLUMNS), *_GREEKS)

_U32, _U64, _I64 = struct.Struct("<I"), struct.Struct("<Q"), struct.Struct("<q")
_HEAD_BYTES = 4_096
_READ_BYTES = 4 * 1_048_576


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


@dataclass(frozen=True)
class ChainFile:
    header: ChainHeader
    spot: np.ndarray
    vix: np.ndarray
    calls: tuple[np.ndarray, ...]
    strikes: tuple[int, ...]
    puts: tuple[np.ndarray, ...]


def candles_file(header: CandleHeader, rows: Sequence[np.ndarray]) -> bytes:
    """``rows[i]`` are the candles of ``header.instruments[i]``, ascending and unique."""
    stamps = _minutes(rows)
    frame = _candles_frame(len(rows))
    body, frames = _body(_candles_header(header), frame, stamps)
    _fill(frames, "", rows, stamps)
    return _compress(body, _level(header))


def with_more(
    data: bytes, more: Sequence[tuple[HeaderInstrument, np.ndarray]], source: str = MIXED
) -> bytes:
    """A ``candles`` file with further instruments in it.

    What it held is copied column by column, never read and written again: every flag, IV and
    the Greeks. ``holds_all`` can tell.
    """
    header, old = _raw(data)
    count = len(header.instruments)
    listed = [*header.instruments, *(entry for entry, _ in more)]
    if len({entry.symbol for entry in listed}) != len(listed):
        raise DayFileError("the file holds that contract already")
    order = _order(header, listed)
    place = {index: at for at, index in enumerate(order)}
    was = (old["stamp"] // 1_000).astype("<i8")
    stamps = np.unique(np.concatenate([was, *(rows["stamp"] for _, rows in more)]))
    wide = replace(header, source=source, instruments=tuple(listed[index] for index in order))
    body, frames = _body(_candles_header(wide), _candles_frame(len(order)), stamps)
    cells = np.ix_(np.searchsorted(stamps, was), [place[index] for index in range(count)])
    for name in _CANDLE_COLUMNS:
        frames[f"{name}_n"] = len(order)
        frames[name][cells] = old[name]
    for index, (_, rows) in enumerate(more, start=count):
        at = np.searchsorted(stamps, rows["stamp"])
        for name, _ in _COLUMNS:
            frames[name][at, place[index]] = rows[name]
    return _compress(body, _level(wide))


def holds_all(after: bytes, before: bytes) -> bool:
    """Whether every value of the older ``candles`` file is in the newer one, at its minute
    and under its symbol, and nothing was added to what it said of its instruments."""
    (new_header, new), (old_header, old) = _raw(after), _raw(before)
    places = {entry: place for place, entry in enumerate(new_header.instruments)}
    if any(entry not in places for entry in old_header.instruments):
        return False
    is_old = np.isin(new["stamp"], old["stamp"])
    if np.count_nonzero(is_old) != len(old):
        return False
    kept = [places[entry] for entry in old_header.instruments]
    return not new["flags"][~is_old][:, kept].any() and all(
        new[name][is_old][:, kept].tobytes() == old[name].tobytes() for name in _CANDLE_COLUMNS
    )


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
    body, frames = _body(_chain_header(header), _chain_frame(width), stamps)
    _fill_spot(frames, "spot_", spot, stamps)
    _fill_spot(frames, "vix_", vix, stamps)
    _fill(frames, "calls_", sides[0], stamps)
    frames["strikes_n"] = width
    frames["strikes"] = np.asarray(strikes, dtype="<i8")
    _fill(frames, "puts_", sides[1], stamps)
    return _compress(body)


def read_candles_file(data: bytes) -> tuple[CandleHeader, list[np.ndarray]]:
    """The header and each instrument's candles. IV and the Greeks are not read."""
    header, frames = _raw(data)
    return header, _instrument_rows(frames, "", len(header.instruments))


def candles_header(path: Path) -> CandleHeader:
    """What a ``candles`` file lists, without its candles: a wide file has millions."""
    try:
        with path.open("rb") as handle:
            reader = zstandard.ZstdDecompressor().stream_reader(handle)
            size = reader.read(_U32.size)
            body = size + reader.read(*_U32.unpack(size))
    except (OSError, struct.error, zstandard.ZstdError) as exc:
        raise DayFileError(f"unreadable: {exc}") from exc
    return _listed(_checked(body, CANDLES_SCHEMA, CANDLES_VERSION))


def is_whole(path: Path) -> bool:
    """Whether a ``candles`` file can be read to its end: its checksum holds, and after the
    header come whole frames. No candle is looked at, so this is quick for a wide file too."""
    try:
        header = candles_header(path)
        size = 0
        with path.open("rb") as handle:
            reader = zstandard.ZstdDecompressor().stream_reader(handle)
            head = reader.read(_U32.size)
            left = _U32.unpack(head)[0]
            while part := reader.read(_READ_BYTES):
                size += len(part)
    except (DayFileError, OSError, struct.error, zstandard.ZstdError):
        return False
    frames = size - left
    return frames > 0 and frames % _candles_frame(len(header.instruments)).itemsize == 0


def read_chain_file(data: bytes) -> ChainFile:
    body, head = _opened(data, CHAIN_SCHEMA, CHAIN_VERSION)
    texts = [head.text() for _ in range(8)]
    header = ChainHeader(*texts[1:], head.integer(_I64))
    try:
        # A frame's size gives the number of strikes.
        (size,) = _U32.unpack_from(body, head.end)
    except struct.error as exc:
        raise DayFileError("the file holds no frame") from exc
    empty, one = (_chain_frame(width).itemsize for width in (0, 1))
    width = (size + _U32.size - empty) // (one - empty)
    if not 0 < width <= MAX_STRIKES:
        raise DayFileError("the frames hold no strike axis")
    frames = _frames(body, head.end, _chain_frame(width))
    if (frames["strikes"] != frames["strikes"][0]).any():
        raise DayFileError("the strike axis changes inside the day")
    return ChainFile(
        header,
        _spot_rows(frames, "spot_"),
        _spot_rows(frames, "vix_"),
        tuple(_instrument_rows(frames, "calls_", width)),
        tuple(frames["strikes"][0].tolist()),
        tuple(_instrument_rows(frames, "puts_", width)),
    )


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
    partial = write_beside(path, data, f".{SOURCE}")
    try:
        os.link(partial, path)
    except FileExistsError:
        return False
    finally:
        partial.unlink()
        sync_folder(path.parent)
    return True


def place_over(path: Path, data: bytes, seen: os.stat_result) -> bool:
    """Replace ``path`` unless it changed since it was ``seen``: another writer comes first."""
    partial = write_beside(path, data, f".{SOURCE}")
    now = path.stat()
    if (now.st_ino, now.st_mtime_ns, now.st_size) != (seen.st_ino, seen.st_mtime_ns, seen.st_size):
        partial.unlink()
        return False
    os.replace(partial, path)
    sync_folder(path.parent)
    return True


def place_own(path: Path, data: bytes, source: str = SOURCE) -> bool:
    """Replace ``path`` only if its own header says ``source`` wrote it."""
    if source_of(path) != source:
        return False
    os.replace(write_beside(path, data, f".{SOURCE}"), path)
    sync_folder(path.parent)
    return True


class _Head:
    """Reads the header record of a file field by field."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self._at = 0
        self.end = len(body)
        self.end = _U32.size + self.integer(_U32)

    def integer(self, layout: struct.Struct) -> int:
        if self._at + layout.size > min(self.end, len(self._body)):
            raise DayFileError("the header is cut short")
        (value,) = layout.unpack_from(self._body, self._at)
        self._at += layout.size
        return value

    def text(self) -> str:
        size = self.integer(_U64)
        raw = self._body[self._at : self._at + size]
        self._at += size
        if self._at > min(self.end, len(self._body)):
            raise DayFileError("the header is cut short")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DayFileError("the header holds something that is no text") from exc


def _opened(data: bytes, schema: str, version: int) -> tuple[bytes, _Head]:
    try:
        with zstandard.ZstdDecompressor().stream_reader(data) as reader:
            body = reader.read()
    except zstandard.ZstdError as exc:
        raise DayFileError(f"unreadable: {exc}") from exc
    return body, _checked(body, schema, version)


def _checked(body: bytes, schema: str, version: int) -> _Head:
    head = _Head(body)
    found = (head.integer(_U32), head.integer(_U32), head.text())
    if found != (TAG_HEADER, version, schema):
        raise DayFileError(f"not a {schema} file of version {version}")
    return head


def _listed(head: _Head) -> CandleHeader:
    texts = [head.text() for _ in range(6)]
    listed = tuple(
        HeaderInstrument(head.text(), head.text(), head.text(), head.integer(_I64), head.text())
        for _ in range(head.integer(_U64))
    )
    return CandleHeader(*texts[1:], instruments=listed)


def _raw(data: bytes) -> tuple[CandleHeader, np.ndarray]:
    """A ``candles`` file's header, and its frames with all that is in them."""
    body, head = _opened(data, CANDLES_SCHEMA, CANDLES_VERSION)
    header = _listed(head)
    return header, _frames(body, head.end, _candles_frame(len(header.instruments)))


def _order(header: CandleHeader, listed: Sequence[HeaderInstrument]) -> list[int]:
    """Where each instrument goes: wide files are in the order of their symbols, the others
    in that of the expiries. A file in no such order keeps the one it has."""

    def key(index: int) -> str:
        return listed[index].symbol if header.segment == WIDE else listed[index].expiry

    held = list(range(len(header.instruments)))
    every = list(range(len(listed)))
    return sorted(every, key=key) if held == sorted(held, key=key) else every


def _level(header: CandleHeader) -> int:
    is_wide = header.segment == WIDE or header.exchange == MCX
    return WIDE_LEVEL if is_wide else ZSTD_LEVEL


def _frames(body: bytes, start: int, frame: np.dtype) -> np.ndarray:
    size = len(body) - start
    if size <= 0 or size % frame.itemsize:
        raise DayFileError("the frames are torn or not of one size")
    frames = np.frombuffer(body, dtype=frame, offset=start)
    if (frames["size"] != frame.itemsize - _U32.size).any() or (frames["tag"] != TAG_DATA).any():
        raise DayFileError("a frame is not what its header promises")
    return frames


def _instrument_rows(frames: np.ndarray, prefix: str, width: int) -> list[np.ndarray]:
    stamps = (frames["stamp"] // 1_000).astype("<i8")
    flags = frames[f"{prefix}flags"] & (SPOT_FLAGS | FLAG_OI)
    columns = {name: frames[f"{prefix}{name}"] for name, _ in _COLUMNS if name != "flags"}
    found = []
    for place in range(width):
        at = np.flatnonzero(flags[:, place])
        rows = np.empty(len(at), CANDLE)
        rows["stamp"], rows["flags"] = stamps[at], flags[at, place]
        for name, values in columns.items():
            rows[name] = values[at, place]
        found.append(rows)
    return found


def _spot_rows(frames: np.ndarray, prefix: str) -> np.ndarray:
    held = frames[frames[f"{prefix}flags"] != 0]
    rows = np.zeros(len(held), CANDLE)
    rows["stamp"] = held["stamp"] // 1_000
    for name, _ in _COLUMNS:
        if name != "oi":
            rows[name] = held[f"{prefix}{name}"]
    return rows


_FRAME_HEAD = (("size", "<u4"), ("tag", "<u4"), ("stamp", "<u8"), ("sequence", "<u8"))


def _candles_frame(width: int) -> np.dtype:
    return np.dtype([*_FRAME_HEAD, *_columns("", width)])


def _chain_frame(width: int) -> np.dtype:
    return np.dtype(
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
    for name in _CANDLE_COLUMNS:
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


def _compress(body: bytearray, level: int = ZSTD_LEVEL) -> bytes:
    return zstandard.ZstdCompressor(level=level, write_checksum=True).compress(body)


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
