"""The folder of day files: where each one is, who wrote it, and what it holds.

A name is taken once. A file is written again only by the source its own header names, and
a file that cannot be read is nobody's to replace.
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
    candles_header,
    is_whole,
    place_new,
    place_own,
    read_candles_file,
)
from app.candles_dhan.names import folder_name

INDEX_FOLDER, CHAIN, FUTURES, EQUITY = "INDEX", "CHAIN", "FUTURES", "EQUITY"
EXPIRY, WIDE = "EXPIRY", "FNO"

Contents = dict[str, tuple[HeaderInstrument, np.ndarray]]
_REMEMBERED = 4
# The names alone are small: enough for every day one answer reaches back to.
_NAMES_REMEMBERED = 100


class Shelf:
    def __init__(self, out: Path, source: str = SOURCE) -> None:
        self.out = out
        self.source = source
        self._read: OrderedDict[Path, tuple[str | None, Contents]] = OrderedDict()
        self._names: OrderedDict[Path, tuple[str | None, frozenset[str]]] = OrderedDict()
        self._whole: dict[Path, bool] = {}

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
        self.forget(path)
        return place_new(path, data) or place_own(path, data, self.source)

    def read(self, path: Path) -> tuple[str | None, Contents]:
        """Who wrote a ``candles`` file and what it holds, by symbol; ``(None, {})`` when
        there is none. Raises ``DayFileError`` for a file that cannot be read."""
        if path in self._read:
            self._read.move_to_end(path)
            return self._read[path]
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            found: tuple[str | None, Contents] = (None, {})
        except OSError as exc:
            raise DayFileError(f"cannot be read ({exc.strerror})") from exc
        else:
            header, rows = read_candles_file(data)
            listed = zip(header.instruments, rows, strict=True)
            found = header.source, {item.symbol: (item, candles) for item, candles in listed}
        self._read[path] = found
        if len(self._read) > _REMEMBERED:
            self._read.popitem(last=False)
        return found

    def names(self, path: Path) -> tuple[str | None, frozenset[str]]:
        """Who wrote a ``candles`` file and which instruments are in it, as ``read`` does, but
        from its header alone: FYERS' wide files are large, and an evening looks at thousands."""
        if path in self._names:
            self._names.move_to_end(path)
            return self._names[path]
        if path.is_file():
            header = candles_header(path)
            listed = frozenset(entry.symbol for entry in header.instruments)
            self._names[path] = header.source, listed
        else:
            self._names[path] = None, frozenset()
        if len(self._names) > _NAMES_REMEMBERED:
            self._names.popitem(last=False)
        return self._names[path]

    def is_whole(self, path: Path) -> bool:
        """Whether the file can be read to its end, which its names alone do not say."""
        if path not in self._whole:
            self._whole[path] = is_whole(path)
        return self._whole[path]

    def contents(self, path: Path) -> Contents:
        """What a file of our own holds; nothing when it is missing or another's."""
        source, found = self.read(path)
        return found if source == self.source else {}

    def forget(self, path: Path) -> None:
        """The file was written past this shelf."""
        self._read.pop(path, None)
        self._names.pop(path, None)
        self._whole.pop(path, None)

    def look_again(self) -> None:
        """Forget what was read, so that the next look is at the disk."""
        self._read.clear()
        self._names.clear()
        self._whole.clear()
