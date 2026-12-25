"""A day's files from Dhan against FYERS', in the groups the operator reads.

FYERS writes a day in parts, from the early evening until after midnight. An underlying whose
files are not all there is named and not compared: half a file would look like a difference.
The same holds for what Dhan has not answered yet.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import date, time
from enum import StrEnum
from pathlib import Path

import numpy as np

from app.candles_dhan.dayfile import (
    MCX,
    DayFileError,
    candles_header,
    read_candles_file,
    read_chain_file,
)
from app.candles_dhan.ist import at
from app.candles_dhan.names import folder_name
from app.candles_dhan.nightly.measure import Far, Measure, Rows, Window, measure
from app.candles_dhan.nightly.side import Line, Listed, Side, rows_of
from app.candles_dhan.shelf import CHAIN, EQUITY, EXPIRY, FUTURES, INDEX_FOLDER, WIDE

# The hours of indices and shares. Contracts have candles to 15:44, and both sources give them.
SESSION = time(9, 15), time(15, 30)
_VIX = "INDIAVIX"
_CASH: Line = ("NSE", "")
_CASH_TITLE = "all shares"
# An instrument that one side lacks matters if it traded in so many minutes. One lot in the
# day's last minutes, which Dhan leaves out at times, does not.
BUSY_MINUTES = 30
# FYERS writes no file for an underlying nothing of which it saw traded. Once so much of a
# group is there, one without a file is taken for that, and not for one that is still to come.
# If that is wrong, the next look puts it right; till then it is Dhan's alone, no gap of Dhan's.
MOSTLY_THERE = 0.75


class Group(StrEnum):
    NIFTY = "NIFTY"
    SENSEX = "SENSEX"
    VIX = "India VIX"
    INDICES = "Other indices"
    MCX = "Commodities"
    STOCKS = "F&O stocks"
    CASH = "Cash stocks"


class Part(StrEnum):
    PRICE = "price"
    FUTURES = "futures"
    OPTIONS = "options"


# What is far apart is the builder's proposal, not the operator's word.
FAR = {
    Part.PRICE: Far(percent=0.25, paise=10),
    Part.FUTURES: Far(percent=0.25, paise=10),
    Part.OPTIONS: Far(percent=5.0, paise=100),
}


class Asked(StrEnum):
    """What the job knows of an instrument that is in FYERS' file alone."""

    ANSWERED = "answered"
    NOT_YET = "not answered yet"
    NOT_LISTED = "not listed"
    # It expired before the job had its first list, so the job never knew of it.
    TOO_OLD = "too old"


@dataclass
class Compared:
    """One part of a group: what both have, and what one side alone has."""

    measure: Measure = field(default_factory=Measure)
    # Instruments with a trade that one side alone has. Without one they are only counted.
    only_ours: list[str] = field(default_factory=list)
    only_theirs: list[str] = field(default_factory=list)
    only_quiet: int = 0
    # Minutes with a trade of those that FYERS alone has, and the ones that traded busily.
    lacking_minutes: int = 0
    lacking_busy: list[str] = field(default_factory=list)
    not_answered: int = 0
    not_listed: list[str] = field(default_factory=list)
    too_old: int = 0


@dataclass
class Expiring:
    """The contracts that expired on the day itself, which Dhan serves only until then. What
    Dhan did not answer counts as missing here: tomorrow it cannot be asked any more."""

    both: int = 0
    only_ours: int = 0
    only_theirs: list[str] = field(default_factory=list)
    # Underlyings whose expired contracts FYERS' files do not hold yet.
    awaited: list[str] = field(default_factory=list)


def _by_group(kind: Callable) -> Callable:
    return lambda: defaultdict(kind)


@dataclass
class DayAgainst:
    day: date
    parts: dict[tuple[Group, Part], Compared] = field(default_factory=_by_group(Compared))
    # How many underlyings with contracts were compared, and what FYERS has not finished yet.
    ready: dict[Group, int] = field(default_factory=_by_group(int))
    unfinished: dict[Group, list[str]] = field(default_factory=_by_group(list))
    # Finished at FYERS, and no file of ours: not written yet, or Dhan does not list it.
    not_ours: dict[Group, list[str]] = field(default_factory=_by_group(list))
    # Indices Dhan does not list, and the chains that need one of them for their spot.
    not_listed: list[str] = field(default_factory=list)
    # Dhan has these, and FYERS no file: it writes none for an underlying without a trade.
    not_at_fyers: list[str] = field(default_factory=list)
    expiring: Expiring = field(default_factory=Expiring)
    # Shares, indices and futures that are far apart in half of their minutes, by the median gap
    # in per cent: a split, or a wrong name. Among thousands no share of closes would show one.
    levels: dict[str, float] = field(default_factory=dict)
    # What the files that repeat the wide ones say: another expiry, other strikes.
    findings: list[str] = field(default_factory=list)
    same_files: int = 0
    unreadable: list[str] = field(default_factory=list)


def compare_day(
    ours: Path,
    theirs: Path,
    day: date,
    asked: Callable[[str], Asked] = lambda symbol: Asked.ANSWERED,
    *,
    awaited: Collection[str] = (),
    with_mcx: bool = True,
    is_special: bool = False,
) -> DayAgainst:
    """``ours`` and ``theirs`` hold a ``1MIN`` each. ``asked`` says of a symbol whether Dhan
    has answered for it. ``awaited``: the titles of files of ours that wait for an answer.
    ``with_mcx``: whether MCX's day is over. A special session has hours
    of its own, so nothing of it counts as late."""
    return _Comparison(ours, theirs, day, asked, awaited, with_mcx, is_special).run()


class _Comparison:
    def __init__(
        self,
        ours: Path,
        theirs: Path,
        day: date,
        asked: Callable[[str], Asked],
        awaited: Collection[str],
        with_mcx: bool,
        is_special: bool,
    ) -> None:
        self._ours, self._theirs = Side(ours, day), Side(theirs, day)
        self._asked, self._awaited, self._with_mcx = asked, awaited, with_mcx
        self._expiry = day.isoformat()
        first, end = SESSION
        self._session = None if is_special else (at(day, first), at(day, end))
        self._indices = self._both(INDEX_FOLDER)
        self.found = DayAgainst(day)
        # By group and folder: the names FYERS has no file of, and how many it has.
        self._absent: dict[tuple[Group, str], list[str]] = defaultdict(list)
        self._there: dict[tuple[Group, str], int] = defaultdict(int)

    def run(self) -> DayAgainst:
        for line in sorted(self._indices):
            self._index(line)
        lines = self._both(WIDE) | self._both(CHAIN) | self._both(FUTURES)
        for line in sorted(lines):
            if self._with_mcx or line[0] != MCX:
                self._contracts(line)
        self._cash({name for exchange, name in lines if exchange == _CASH[0]})
        self._settle_absent()
        return self.found

    def _both(self, folder: str) -> set[Line]:
        return self._ours.lines(folder) | self._theirs.lines(folder)

    # --- the groups -------------------------------------------------------------------------

    def _index(self, line: Line) -> None:
        group = Group.VIX if line[1] == _VIX else self._group(line)
        listed = self._theirs.listed(INDEX_FOLDER, line)
        if listed and self._asked(listed[0].symbol) in (Asked.NOT_LISTED, Asked.TOO_OLD):
            self.found.not_listed.append(" ".join(line))
            return
        pair = self._pair(group, INDEX_FOLDER, line, line[1])
        if pair is not None:
            self._add(group, Part.PRICE, *map(rows_of, pair), self._session)

    def _contracts(self, line: Line) -> None:
        group, name = self._group(line), " ".join(line)
        has_ours, has_theirs = (side.has(WIDE, line) for side in (self._ours, self._theirs))
        if not has_ours and not has_theirs:  # not one contract of it traded
            self._other_files(line, is_awaited=False)
            return
        if has_theirs and not self._is_finished(line):
            self.found.unfinished[group].append(line[1])
            return
        if has_theirs and not has_ours:
            pair = self._without_ours(line)
        else:
            pair = self._pair(group, WIDE, line, line[1])
        if pair is None:
            return
        mine, others = pair
        is_awaited = self._has_expiring(mine) and not self._has_expiring(others)
        if is_awaited:
            self.found.expiring.awaited.append(name)
            self.found.expiring.only_ours += len(self._expiring(mine))
            mine = [(item, rows) for item, rows in mine if item.expiry != self._expiry]
        else:
            self._count_expiring(mine, others)
        for part, kind in ((Part.FUTURES, "future"), (Part.OPTIONS, "option")):
            self._add(group, part, rows_of(mine, kind), rows_of(others, kind), None)
        self.found.ready[group] += 1
        self._other_files(line, is_awaited=is_awaited)

    def _cash(self, underlyings: set[str]) -> None:
        pair = self._pair(Group.CASH, EQUITY, _CASH, _CASH_TITLE)
        if pair is None:
            return

        def shares(listed: Listed, *, of_fno: bool) -> Rows:
            return {
                item.symbol: rows
                for item, rows in listed
                if (_share(item.symbol) in underlyings) is of_fno
            }

        for group, of_fno in ((Group.STOCKS, True), (Group.CASH, False)):
            sides = (shares(listed, of_fno=of_fno) for listed in pair)
            self._add(group, Part.PRICE, *sides, self._session)

    def _group(self, line: Line) -> Group:
        exchange, name = line
        if exchange == MCX:
            return Group.MCX
        if line in (("NSE", "NIFTY"), ("BSE", "SENSEX")):
            return Group(name)
        return Group.INDICES if line in self._indices else Group.STOCKS

    # --- whether both are there ----------------------------------------------------------------

    def _pair(
        self, group: Group, folder: str, line: Line, name: str
    ) -> tuple[Listed, Listed] | None:
        """What both files hold. If one of them is not there, that is noted."""
        if not self._theirs.has(folder, line):
            self._absent[(group, folder)].append(name)
            return None
        self._there[(group, folder)] += 1
        if not self._ours.has(folder, line):
            self.found.not_ours[group].append(name)
            return None
        mine = self._read("Dhan", self._ours, folder, line)
        others = self._read("FYERS", self._theirs, folder, line)
        return (mine, others) if mine is not None and others is not None else None

    def _read(self, whose: str, side: Side, folder: str, line: Line) -> Listed | None:
        try:
            header, rows = read_candles_file(side.path(folder, line).read_bytes())
        except (DayFileError, OSError) as exc:
            self.found.unreadable.append(f"{folder} {' '.join(line)} of {whose}: {exc}")
            return None
        return list(zip(header.instruments, rows, strict=True))

    def _settle_absent(self) -> None:
        """What FYERS has no file of: still to come, or never."""
        for (group, folder), names in self._absent.items():
            there = self._there[(group, folder)]
            if there >= MOSTLY_THERE * (there + len(names)):
                self.found.not_at_fyers += [f"{folder} {name}" for name in names]
            else:
                self.found.unfinished[group] += names

    def _without_ours(self, line: Line) -> tuple[Listed, Listed] | None:
        """No contract of it has a candle at Dhan: each is asked about by itself."""
        others = self._read("FYERS", self._theirs, WIDE, line)
        return ([], others) if others is not None else None

    def _is_finished(self, line: Line) -> bool:
        """FYERS' wide file may be made before all its contracts are fetched. Its chain and its
        futures' file come only after them, and nothing of these is missing in the wide one."""
        mine, others = (side.listed(WIDE, line) for side in (self._ours, self._theirs))
        lacks_options = not any(item.kind == "option" for item in others)
        if lacks_options and any(item.kind == "option" for item in mine):
            return False
        if self._ours.has(CHAIN, line) and not self._theirs.has(CHAIN, line):
            return False
        if not self._ours.has(FUTURES, line):
            return True
        futures = {item.symbol for item in self._theirs.listed(FUTURES, line)}
        return bool(futures) and futures <= {item.symbol for item in others}

    def _has_expiring(self, listed: Listed) -> bool:
        return any(item.expiry == self._expiry for item, _ in listed)

    def _count_expiring(self, mine: Listed, others: Listed) -> None:
        left, right = self._expiring(mine), self._expiring(others)
        count = self.found.expiring
        count.both += len(left & right)
        count.only_ours += len(left - right)
        lacking = sorted(right - left)
        count.only_theirs += [one for one in lacking if self._asked(one) is not Asked.TOO_OLD]

    def _expiring(self, listed: Listed) -> set[str]:
        return {item.symbol for item, rows in listed if item.expiry == self._expiry and len(rows)}

    # --- the numbers ----------------------------------------------------------------------------

    def _add(
        self, group: Group, part: Part, mine: Rows, others: Rows, session: Window | None
    ) -> None:
        one = self.found.parts[(group, part)]
        # An index has no volume at all; for the rest a candle without one is no trade.
        is_index = part is Part.PRICE and group not in (Group.STOCKS, Group.CASH)
        found = measure(mine, others, session, FAR[part])
        one.measure += replace(found, fuller_lasts=0) if is_index else found
        if part is not Part.OPTIONS:
            self._find_levels(mine, others, FAR[part])
        for symbol in sorted(mine.keys() - others.keys()):
            if is_index or _is_traded(mine[symbol]):
                one.only_ours.append(symbol)
            else:
                one.only_quiet += 1
        for symbol in sorted(others.keys() - mine.keys()):
            asked = self._asked(symbol)
            if asked is Asked.TOO_OLD:
                one.too_old += 1
            elif asked is Asked.NOT_YET:
                one.not_answered += 1
            elif not is_index and not _is_traded(others[symbol]):
                one.only_quiet += 1
            elif asked is Asked.NOT_LISTED:
                one.not_listed.append(symbol)
            else:
                one.only_theirs.append(symbol)
                minutes = len(others[symbol]) if is_index else _minutes_of_trade(others[symbol])
                one.lacking_minutes += minutes
                if minutes >= BUSY_MINUTES:
                    one.lacking_busy.append(symbol)

    def _find_levels(self, mine: Rows, others: Rows, far: Far) -> None:
        for symbol in mine.keys() & others.keys():
            percent, paise = _median_gap(mine[symbol], others[symbol])
            if percent > far.percent and paise > far.paise:
                self.found.levels[symbol] = round(percent, 2)

    # --- the files that repeat the wide one ----------------------------------------------------

    def _other_files(self, line: Line, *, is_awaited: bool) -> None:
        """A chain, the later expiries and the futures hold what the wide file holds; what can
        differ is which contracts they took. While FYERS lacks what expired today, its chain
        and its futures of the day are not finished either."""
        title = " ".join(line)
        if not is_awaited:
            for folder, same in ((FUTURES, self._same_contracts), (CHAIN, self._same_chain)):
                paths = [side.path(folder, line) for side in (self._ours, self._theirs)]
                if self._ours.title(paths[0]) in self._awaited:
                    continue
                if folder == CHAIN and self._is_explained(line, *paths):
                    continue
                same(f"{folder} {title}", *(p if p.is_file() else None for p in paths))
        mine, others = (side.expiries(line) for side in (self._ours, self._theirs))
        for expiry in sorted(mine.keys() | others.keys()):
            expected = self._ours.title(self._ours.expiry_path(line, expiry))
            if expected not in self._awaited:
                name = f"{EXPIRY} {title} {expiry}"
                self._same_chain(name, mine.get(expiry), others.get(expiry))

    def _is_explained(self, line: Line, mine: Path, other: Path) -> bool:
        """Whether one side has no chain for a reason that is told elsewhere: Dhan does not list
        the index itself, or FYERS wrote nothing at all of the underlying."""
        title = " ".join(line)
        has_mine, has_other = mine.is_file(), other.is_file()
        if has_other and not has_mine and title in self.found.not_listed:
            self.found.not_listed.append(f"{CHAIN} {title}")
            return True
        if has_mine and not has_other and not self._theirs.has(WIDE, line):
            self.found.not_at_fyers.append(f"{CHAIN} {title}")
            return True
        return False

    def _same_contracts(self, title: str, mine: Path | None, other: Path | None) -> None:
        if self._is_one_missing(title, mine, other):
            return
        try:
            left, right = ({i.symbol for i in candles_header(p).instruments} for p in (mine, other))
        except DayFileError as exc:
            self.found.unreadable.append(f"{title}: {exc}")
            return
        self._note(title, len(left - right), len(right - left), "contracts")

    def _same_chain(self, title: str, mine: Path | None, other: Path | None) -> None:
        if self._is_one_missing(title, mine, other):
            return
        try:
            left, right = (read_chain_file(path.read_bytes()) for path in (mine, other))
        except (DayFileError, OSError) as exc:
            self.found.unreadable.append(f"{title}: {exc}")
            return
        expiries = left.header.expiry_date, right.header.expiry_date
        if expiries[0] != expiries[1]:
            self.found.findings.append(
                f"{title}: Dhan's is of {expiries[0]}, FYERS' of {expiries[1]}"
            )
            return
        strikes = set(left.strikes), set(right.strikes)
        self._note(title, len(strikes[0] - strikes[1]), len(strikes[1] - strikes[0]), "strikes")

    def _is_one_missing(self, title: str, mine: Path | None, other: Path | None) -> bool:
        if mine is not None and other is not None:
            return False
        if mine is not None or other is not None:
            whose = "FYERS" if mine is None else "Dhan"
            self.found.findings.append(f"{title}: only from {whose}")
        return True

    def _note(self, title: str, only_ours: int, only_theirs: int, what: str) -> None:
        if only_ours or only_theirs:
            words = f"{only_ours} {what} only from Dhan, {only_theirs} only from FYERS"
            self.found.findings.append(f"{title}: {words}")
        else:
            self.found.same_files += 1


def _share(symbol: str) -> str:
    """The folder's name of a share: ``M_M`` of ``NSE:M&M-EQ``. A name can have a hyphen."""
    return folder_name(symbol[symbol.find(":") + 1 : symbol.rfind("-")])


def _is_traded(rows: np.ndarray) -> bool:
    return bool(rows["volume"].any())


def _minutes_of_trade(rows: np.ndarray) -> int:
    return int(np.count_nonzero(rows["volume"]))


def _median_gap(ours: np.ndarray, theirs: np.ndarray) -> tuple[float, float]:
    """Of the closes: in per cent and in paise."""
    _, a, b = np.intersect1d(
        ours["stamp"], theirs["stamp"], assume_unique=True, return_indices=True
    )
    before = theirs["close"][b]
    priced = before > 0
    if not priced.any():
        return 0.0, 0.0
    paise = np.abs(ours["close"][a] - before)[priced]
    return float(np.median(100.0 * paise / before[priced])), float(np.median(paise))


__all__ = ["Asked", "Compared", "DayAgainst", "Expiring", "Group", "Part", "compare_day"]
