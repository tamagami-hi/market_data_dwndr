"""The folder of day files: where each one is, who wrote it, and what it holds.

A name is taken once. A file is written again only by the source its own header names.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import date
from pathlib import Path

import numpy as np

from app.candles_dhan.dayfile import (
    SOURCE,
    SUFFIX,
    TIMEFRAME,
    DayFileError,
    HeaderInstrument,
    place_new,
    place_own,
    read_candles_file,
    source_of,
)
from app.candles_dhan.names import folder_name

INDEX_FOLDER, CHAIN, FUTURES, EQUITY = "INDEX", "CHAIN", "FUTURES", "EQUITY"
EXPIRY, WIDE = "EXPIRY", "FNO"

Contents = dict[str, tuple[HeaderInstrument, np.ndarray]]
_REMEMBERED = 4


class Shelf:
    def __init__(self, out: Path, source: str = SOURCE) -> None:
        self.out = out
        self.source = source
        self._read: OrderedDict[Path, Contents] = OrderedDict()

    def path(self, folder: str, exchange: str, name: str, day: date) -> Path:
        place = self.out / TIMEFRAME / folder / exchange
        if name:
            place /= folder_name(name)
        return place / f"{day:%Y}" / f"{day}{SUFFIX}"

    def expiry_path(self, exchange: str, name: str, day: date, expiry: date) -> Path:
        return self.path(EXPIRY, exchange, name, day).with_name(f"{day}") / f"{expiry}{SUFFIX}"

    def title(self, path: Path) -> str:
        place = path.relative_to(self.out / TIMEFRAME).as_posix()
        return place.removesuffix(SUFFIX).replace("/", " ")

    def put(self, path: Path, data: bytes) -> bool:
        """Place a file under a free name, or over one of our own. False: it is another's."""
        self._read.pop(path, None)
        return place_new(path, data) or place_own(path, data, self.source)

    def is_anothers(self, path: Path) -> bool:
        return path.exists() and source_of(path) != self.source

    def contents(self, path: Path) -> Contents:
        """What a ``candles`` file of our own holds, by symbol; nothing if there is none."""
        if path in self._read:
            self._read.move_to_end(path)
            return self._read[path]
        found: Contents = {}
        try:
            header, rows = read_candles_file(path.read_bytes())
        except (FileNotFoundError, DayFileError):
            pass
        else:
            if header.source == self.source:
                listed = zip(header.instruments, rows, strict=True)
                found = {item.symbol: (item, candles) for item, candles in listed}
        self._read[path] = found
        if len(self._read) > _REMEMBERED:
            self._read.popitem(last=False)
        return found

    def look_again(self) -> None:
        """Forget what was read, so that the next look is at the disk."""
        self._read.clear()
