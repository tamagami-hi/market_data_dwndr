"""A day from Dhan against the same day from FYERS, candle by candle.

It settles what only real answers can: where a stamp stands, whether prices, volumes and
open interest agree, whether a split was worked in, and whether an index has its own name.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from app.candles_dhan.dayfile import (
    FLAG_OI,
    FLAG_VOLUME,
    PRICES,
    SUFFIX,
    TIMEFRAME,
    DayFileError,
    read_candles_file,
    read_chain_file,
)
from app.candles_dhan.ist import MINUTE
from app.candles_dhan.shelf import CHAIN, EQUITY, EXPIRY, FUTURES, INDEX_FOLDER, WIDE

FOLDERS = (INDEX_FOLDER, CHAIN, FUTURES, EQUITY, EXPIRY, WIDE)
# A median price this far off is another level, not another print.
_LEVEL = 0.02
_NIFTY = ("INDEX", "NSE", "NIFTY")
_EXAMPLES = 12

Legs = dict[str, np.ndarray]


@dataclass
class Tally:
    files: int = 0
    minutes: int = 0
    same_prices: int = 0
    same_volume: int = 0
    same_oi: int = 0
    oi_only_ours: int = 0
    oi_only_theirs: int = 0
    only_ours: int = 0
    only_theirs: int = 0
    # Minutes only FYERS has, in which nothing was traded.
    only_theirs_quiet: int = 0
    instruments_only_ours: int = 0
    instruments_only_theirs: int = 0


@dataclass
class Comparison:
    day: date
    folders: dict[str, Tally] = field(default_factory=lambda: defaultdict(Tally))
    files_only_ours: list[str] = field(default_factory=list)
    files_only_theirs: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    chains_with_other_strikes: list[str] = field(default_factory=list)
    # The median of our price over theirs, where it is not one.
    levels: dict[str, float] = field(default_factory=dict)
    # Whether NIFTY agrees only when our stamps are moved a minute back. None: not known.
    shifted: bool | None = None

    def text(self) -> str:
        if not self.folders:
            return f"There is nothing to compare for {self.day}: no file is on both sides."
        lines = [f"Dhan against FYERS, {self.day}. Shares are of the minutes both have.", ""]
        head = ("files", "minutes", "prices", "volume", "OI", "only Dhan", "only FYERS")
        lines.append(f"{'':9}" + "".join(f"{name:>12}" for name in head))
        for folder in FOLDERS:
            if folder in self.folders:
                lines.append(_row(folder, self.folders[folder]))
        lines += ["", *self._findings()]
        return "\n".join(lines)

    def _findings(self) -> list[str]:
        found = []
        if self.shifted:
            found.append("STAMPS: Dhan stamps a candle's end. NIFTY agrees one minute earlier.")
        elif self.shifted is False:
            found.append("Stamps agree: both name a candle by its start.")
        quiet = sum(tally.only_theirs_quiet for tally in self.folders.values())
        if quiet:
            found.append(f"{quiet:,} minutes only FYERS has are minutes without a trade.")
        if self.levels:
            some = [f"{name} x{ratio:.4g}" for name, ratio in sorted(self.levels.items())]
            found.append(
                f"ANOTHER PRICE LEVEL ({len(some)}): a split one side has worked in, or a "
                f"wrong name: {_some(some)}"
            )
        for title, names in (
            ("CHAINS WITH OTHER STRIKES", self.chains_with_other_strikes),
            ("Files only from Dhan", self.files_only_ours),
            ("Files only from FYERS", self.files_only_theirs),
            ("UNREADABLE", self.unreadable),
        ):
            if names:
                found.append(f"{title} ({len(names)}): {_some(names)}")
        return found


def compare(ours: Path, theirs: Path, day: date) -> Comparison:
    """``ours`` and ``theirs`` are OHLC roots, each with its own ``1MIN``."""
    result = Comparison(day)
    mine, others = _files(ours, day), _files(theirs, day)
    result.files_only_ours = sorted(mine.keys() - others.keys())
    result.files_only_theirs = sorted(others.keys() - mine.keys())
    levels: dict[str, float] = {}
    for title in sorted(mine.keys() & others.keys()):
        folder = title.split(" ", 1)[0]
        try:
            left, right = _legs(folder, mine[title]), _legs(folder, others[title])
        except DayFileError:
            result.unreadable.append(title)
            continue
        tally = result.folders[folder]
        tally.files += 1
        tally.instruments_only_ours += len(left.keys() - right.keys())
        tally.instruments_only_theirs += len(right.keys() - left.keys())
        if folder in (CHAIN, EXPIRY) and left.keys() != right.keys():
            result.chains_with_other_strikes.append(title)
        if tuple(title.split(" ")[:3]) == _NIFTY:
            result.shifted = _is_shifted(left, right)
        for name in left.keys() & right.keys():
            _count(tally, left[name], right[name])
            ratio = _ratio(left[name], right[name])
            if folder in (INDEX_FOLDER, EQUITY) and ratio and abs(ratio - 1) > _LEVEL:
                levels[name] = ratio
    result.levels = levels
    return result


def _files(root: Path, day: date) -> dict[str, Path]:
    """The day's files by title: ``CHAIN NSE NIFTY 2026 2026-12-29``."""
    base = root / TIMEFRAME
    return {
        path.relative_to(base).as_posix().removesuffix(SUFFIX).replace("/", " "): path
        for path in _found(base, day)
    }


def _found(base: Path, day: date) -> Iterator[Path]:
    for folder in FOLDERS:
        if folder == EXPIRY:
            yield from (base / folder).glob(f"*/*/{day:%Y}/{day}/*{SUFFIX}")
        else:
            depth = "*" if folder == EQUITY else "*/*"
            yield from (base / folder).glob(f"{depth}/{day:%Y}/{day}{SUFFIX}")


def _legs(folder: str, path: Path) -> Legs:
    data = path.read_bytes()
    if folder not in (CHAIN, EXPIRY):
        header, rows = read_candles_file(data)
        return {item.symbol: found for item, found in zip(header.instruments, rows, strict=True)}
    chain = read_chain_file(data)
    legs = {"spot": chain.spot, "India VIX": chain.vix}
    for side, rows in (("CE", chain.calls), ("PE", chain.puts)):
        legs |= {f"{k}{side}": found for k, found in zip(chain.strikes, rows, strict=True)}
    return legs


def _count(tally: Tally, ours: np.ndarray, theirs: np.ndarray) -> None:
    _, left, right = np.intersect1d(ours["stamp"], theirs["stamp"], return_indices=True)
    a, b = ours[left], theirs[right]
    tally.minutes += len(a)
    tally.same_prices += int(np.count_nonzero(np.all([a[p] == b[p] for p in PRICES], axis=0)))
    for name, flag in (("volume", FLAG_VOLUME), ("oi", FLAG_OI)):
        known, others = (a["flags"] & flag) != 0, (b["flags"] & flag) != 0
        same = (known == others) & (a[name] == b[name])
        if name == "volume":
            tally.same_volume += int(np.count_nonzero(same))
        else:
            tally.same_oi += int(np.count_nonzero(same))
            tally.oi_only_ours += int(np.count_nonzero(known & ~others))
            tally.oi_only_theirs += int(np.count_nonzero(others & ~known))
    tally.only_ours += len(ours) - len(a)
    tally.only_theirs += len(theirs) - len(b)
    alone = np.delete(theirs, right)
    tally.only_theirs_quiet += int(np.count_nonzero(alone["volume"] == 0))


def _ratio(ours: np.ndarray, theirs: np.ndarray) -> float | None:
    _, left, right = np.intersect1d(ours["stamp"], theirs["stamp"], return_indices=True)
    prices, others = ours["close"][left], theirs["close"][right]
    priced = others > 0
    return float(np.median(prices[priced] / others[priced])) if priced.any() else None


def _is_shifted(left: Legs, right: Legs) -> bool | None:
    [ours], [theirs] = left.values(), right.values()

    def agreeing(offset: int) -> int:
        moved = ours["stamp"] - offset
        _, a, b = np.intersect1d(moved, theirs["stamp"], return_indices=True)
        return int(np.count_nonzero(ours["close"][a] == theirs["close"][b]))

    as_they_are, moved_back = agreeing(0), agreeing(MINUTE)
    return None if as_they_are == moved_back else moved_back > as_they_are


def _row(folder: str, tally: Tally) -> str:
    def share(count: int) -> str:
        return f"{100 * count / tally.minutes:.2f}%" if tally.minutes else "-"

    cells = (
        f"{tally.files:,}",
        f"{tally.minutes:,}",
        share(tally.same_prices),
        share(tally.same_volume),
        share(tally.same_oi),
        f"{tally.only_ours:,}",
        f"{tally.only_theirs:,}",
    )
    return f"{folder:9}" + "".join(f"{cell:>12}" for cell in cells)


def _some(names: list[str]) -> str:
    more = f" and {len(names) - _EXAMPLES} more" if len(names) > _EXAMPLES else ""
    return re.sub(r"\s+", " ", ", ".join(names[:_EXAMPLES])) + more
