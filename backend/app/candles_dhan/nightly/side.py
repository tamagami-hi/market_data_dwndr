"""One source's files of a day, wherever its folder is."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from pathlib import Path

import numpy as np

from app.candles_dhan.dayfile import (
    SUFFIX,
    TIMEFRAME,
    CandleHeader,
    DayFileError,
    HeaderInstrument,
    candles_header,
)
from app.candles_dhan.nightly.measure import Rows
from app.candles_dhan.shelf import EXPIRY

# An exchange and the folder's name of an underlying, which is not always its name (M_M).
Line = tuple[str, str]
Listed = list[tuple[HeaderInstrument, np.ndarray]]


class Side:
    def __init__(self, root: Path, day: date) -> None:
        """``root`` holds a ``1MIN``."""
        self._base = root / TIMEFRAME
        self._day = day
        self._headers: dict[Path, CandleHeader | None] = {}

    def lines(self, folder: str) -> set[Line]:
        found = (self._base / folder).glob(f"*/*/{self._day:%Y}/{self._day}{SUFFIX}")
        return {(path.parts[-4], path.parts[-3]) for path in found}

    def path(self, folder: str, line: Line) -> Path:
        exchange, name = line
        place = self._base / folder / exchange
        return (place / name if name else place) / f"{self._day:%Y}" / f"{self._day}{SUFFIX}"

    def has(self, folder: str, line: Line) -> bool:
        return self.path(folder, line).is_file()

    def title(self, path: Path) -> str:
        """As the writers name a file that waits (``Shelf.title``)."""
        place = path.relative_to(self._base).as_posix()
        return place.removesuffix(SUFFIX).replace("/", " ")

    def expiry_path(self, line: Line, expiry: str) -> Path:
        return self.path(EXPIRY, line).with_name(f"{self._day}") / f"{expiry}{SUFFIX}"

    def expiries(self, line: Line) -> dict[str, Path]:
        folder = self.path(EXPIRY, line).with_name(f"{self._day}")
        return {path.name.removesuffix(SUFFIX): path for path in folder.glob(f"*{SUFFIX}")}

    def listed(self, folder: str, line: Line) -> tuple[HeaderInstrument, ...]:
        """What a ``candles`` file lists; nothing if it is missing or cannot be read."""
        path = self.path(folder, line)
        if path not in self._headers:
            try:
                self._headers[path] = candles_header(path) if path.is_file() else None
            except DayFileError:
                self._headers[path] = None
        header = self._headers[path]
        return header.instruments if header is not None else ()


def rows_of(listed: Iterable[tuple[HeaderInstrument, np.ndarray]], kind: str | None = None) -> Rows:
    return {item.symbol: rows for item, rows in listed if kind is None or item.kind == kind}
