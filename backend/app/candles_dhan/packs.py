"""Raw answers in one file for each session and segment.

A pack is a row of zstd frames, one for each answer, each holding one JSON line. So one
answer can be read alone, and ``zstdcat`` reads the whole file as JSON lines. A frame is on
the disk before the index knows it; what a crash left torn at the end is cut.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import BinaryIO

import zstandard

from app.candles_dhan.client import INTRADAY, ROLLING, Ask, Reply
from app.candles_dhan.files import make_folder, sync_folder
from app.candles_dhan.instruments import Instrument

PACK_SUFFIX = ".jsonl.zst"
_LEVEL = 9


@dataclass(frozen=True)
class Place:
    pack: str
    offset: int
    size: int


@dataclass(frozen=True)
class Record:
    """One answer with everything needed to index it again."""

    ask: Ask
    reply: Reply
    asked_at: int
    # Asked when its last day was over, so it holds that day whole.
    whole: bool


def encode(record: Record) -> bytes:
    item = record.ask.instrument
    expiry = item.expiry.isoformat() if item.expiry else ""
    line = {
        "path": record.ask.path,
        "ask": record.ask.body,
        "of": [
            item.exchange,
            item.name,
            item.series,
            expiry,
            item.strike_paise,
            item.side,
            item.flag,
        ],
        "first": record.ask.first.isoformat(),
        "last": record.ask.last.isoformat(),
        "asked_at": record.asked_at,
        "whole": record.whole,
        "refusal": record.reply.refusal,
        "answer": record.reply.text,
    }
    data = json.dumps(line, ensure_ascii=False).encode("utf-8") + b"\n"
    return zstandard.ZstdCompressor(level=_LEVEL).compress(data)


def decode(frame: bytes) -> Record:
    line = json.loads(zstandard.ZstdDecompressor().decompress(frame))
    exchange, name, series, expiry, strike, side, flag = line["of"]
    body = line["ask"]
    item = Instrument(
        exchange,
        body["exchangeSegment"],
        # An expired option was asked by its underlying's id: it has none of its own here.
        int(body["securityId"]) if line["path"] == INTRADAY else 0,
        body["instrument"],
        name,
        series,
        date.fromisoformat(expiry) if expiry else None,
        strike,
        side,
        flag,
    )
    first, last = date.fromisoformat(line["first"]), date.fromisoformat(line["last"])
    ask = Ask(line["path"], item, first, last, body)
    reply = Reply(line["answer"], line["refusal"])
    return Record(ask, reply, line["asked_at"], line["whole"])


class Packs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._open: dict[str, BinaryIO] = {}

    def append(self, session: date, segment: str, frame: bytes) -> Place:
        name = f"{session}/{segment}{PACK_SUFFIX}"
        handle = self._handle(name)
        offset = handle.seek(0, os.SEEK_END)
        handle.write(frame)
        handle.flush()
        os.fsync(handle.fileno())
        return Place(name, offset, len(frame))

    def read(self, place: Place) -> bytes:
        with (self.root / place.pack).open("rb") as handle:
            handle.seek(place.offset)
            return handle.read(place.size)

    def names(self) -> list[str]:
        found = self.root.glob(f"*/*{PACK_SUFFIX}")
        return sorted(path.relative_to(self.root).as_posix() for path in found)

    def size(self, name: str) -> int:
        return (self.root / name).stat().st_size

    def tail(self, name: str, start: int) -> Iterator[tuple[Place, bytes]]:
        """The whole frames after ``start``; whatever is torn behind them is cut off."""
        path = self.root / name
        with path.open("rb") as handle:
            handle.seek(start)
            data = handle.read()
        at = 0
        while at < len(data):
            size = _frame_size(data[at:])
            if size is None:
                os.truncate(path, start + at)
                return
            yield Place(name, start + at, size), data[at : at + size]
            at += size

    def remove(self, name: str) -> None:
        handle = self._open.pop(name, None)
        if handle is not None:
            handle.close()
        path = self.root / name
        path.unlink(missing_ok=True)
        if path.parent.is_dir() and not any(path.parent.iterdir()):
            path.parent.rmdir()

    def move(self, name: str, folder: Path) -> None:
        handle = self._open.pop(name, None)
        if handle is not None:
            handle.close()
        path, target = self.root / name, folder / name
        make_folder(target.parent)
        os.replace(path, target)
        sync_folder(target.parent)
        if not any(path.parent.iterdir()):
            path.parent.rmdir()

    def close(self) -> None:
        for handle in self._open.values():
            handle.close()
        self._open = {}

    def _handle(self, name: str) -> BinaryIO:
        if name not in self._open:
            path = self.root / name
            make_folder(path.parent)
            self._open[name] = path.open("ab")
            sync_folder(path.parent)
        return self._open[name]


def _frame_size(data: bytes) -> int | None:
    reader = zstandard.ZstdDecompressor().decompressobj()
    try:
        reader.decompress(data)
    except zstandard.ZstdError:
        return None
    return len(data) - len(reader.unused_data) if reader.eof else None


__all__ = ["INTRADAY", "PACK_SUFFIX", "ROLLING", "Packs", "Place", "Record", "decode", "encode"]
