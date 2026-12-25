"""Whose candles Dhan gives for a live future on days before the last expiry.

FYERS keeps a live future's history by its place in the row: ``NIFTY26DECFUT``, the nearest
one in December, holds October's candles in October, with later splits worked in. If Dhan
does the same, those days must not be taken for the contract's own. If Dhan keeps them by
contract, it has what FYERS cannot give. The contracts that have expired tell: FYERS serves
each of them by itself.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from app.candles_dhan.build import listing_days
from app.candles_dhan.catalogue import key_of
from app.candles_dhan.dayfile import DayFileError, HeaderInstrument
from app.candles_dhan.instruments import FUTURES as FUTURE_KINDS
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.ist import DAY_SECONDS, OFFSET_SECONDS, days_between, ist_day
from app.candles_dhan.shelf import FUTURES, Shelf
from app.candles_dhan.store import Store

# With fewer minutes in which both traded, a day tells nothing.
LEAST_MINUTES = 10
# The share of a day's minutes that are the same but for a constant factor (a split). Measured
# on 25 December 2026: 8,017 days that FYERS' older files had copied 0.51 to 1; 8,491 days of
# two different contracts, MCX's thin ones among them, 0 to 0.22.
SAME, OTHER = 0.5, 0.2
# Of the days on which both have the same contract, so many have to be the same.
LEAST_AGREED = 0.9
_PRICE_TOLERANCE, _VOLUME_TOLERANCE = 0.0005, 0.002
_MCX = "MCX"
NO_COPY, COPIED = "no expired one's", "another contract's"
UNBORN = "before it was listed"
UNCLEAR, TOO_FEW, NO_FILE = "unclear", "too few minutes", "no file"
_VERDICTS = (NO_COPY, COPIED, UNBORN, UNCLEAR, TOO_FEW, NO_FILE)
_MOST_EXAMPLES = 6


@dataclass
class Ranks:
    # By underlying and the contract's month, then by verdict: how many days.
    days: dict[tuple[str, date], Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    examples: list[str] = field(default_factory=list)
    contracts: set[tuple[str, str, date]] = field(default_factory=set)
    # Underlyings of which FYERS' files hold no contract that has expired.
    without: list[str] = field(default_factory=list)
    has_looked: bool = False
    # Days after the last expiry, on which FYERS has the same contract's own candles: how many
    # were compared, and how many were the same, by underlying. Where those are not the same,
    # a copy would not be recognised either.
    compared: Counter[str] = field(default_factory=Counter)
    agreed: Counter[str] = field(default_factory=Counter)

    def count(self, verdict: str) -> int:
        return sum(found[verdict] for found in self.days.values())

    def text(self) -> str:
        lines = []
        if self.days:
            lines += [
                f"Futures before the last expiry, {len(self.contracts)} contracts: whose candles "
                "does Dhan give? Counted in days of a contract.",
                f"{'':8}" + "".join(f"{name:>22}" for name in _VERDICTS),
            ]
            by_month: dict[date, Counter[str]] = defaultdict(Counter)
            for (_, month), found in self.days.items():
                by_month[month] += found
            for month, found in sorted(by_month.items()):
                cells = "".join(f"{found[name]:>22,}" for name in _VERDICTS)
                lines.append(f"{month:%b %Y}{cells}")
            lines += [
                *(f"  {line}" for line in self.examples),
                f"After the last expiry, where both must be the same, they agree on "
                f"{self.agreed.total():,} of {self.compared.total():,} days.",
                self._verdict(),
            ]
        elif self.has_looked or not self.without:
            lines.append("Futures before the last expiry: Dhan gave no candle for those days.")
        if self.without:
            some = ", ".join(self.without[:_MOST_EXAMPLES])
            more = " and more" if len(self.without) > _MOST_EXAMPLES else ""
            lines.append(
                f"Not compared, no expired contract in FYERS' FUTURES files: {some}{more}."
            )
        return "\n".join(lines)

    def _verdict(self) -> str:
        if self.count(COPIED):
            return (
                "BY PLACE IN THE ROW, as FYERS: these days hold other contracts' candles. Do not "
                "set DHAN_CANDLES_FROM before the job leaves them out."
            )
        if self.count(UNBORN):
            return (
                "CANDLES BEFORE A CONTRACT WAS LISTED cannot be its own. Do not set "
                "DHAN_CANDLES_FROM before it is known whose they are."
            )
        if not self.compared:
            return "This tells nothing yet: no day after the last expiry could be compared."
        telling = {
            line for line, days in self.compared.items() if self.agreed[line] >= LEAST_AGREED * days
        }
        if not telling:
            return (
                "This tells nothing: Dhan and FYERS do not count the trades of one contract alike, "
                "so a copy would not be recognised either."
            )
        seen = sorted(line for line in telling if self._has_its_own(line))
        if not seen:
            return "This tells nothing yet: no day could be compared."
        rest = sorted({line for line, _ in self.days} - set(seen))
        return (
            "Dhan gives each contract its own candles, which FYERS cannot for a live one. "
            f"Seen on {', '.join(map(self._with_days, seen))}."
        ) + (
            f" Not told for {', '.join(map(self._with_days, rest))}: on the days on which both "
            "must be the same, too few of their minutes are."
            if rest
            else ""
        )

    def _with_days(self, line: str) -> str:
        return f"{line} ({self.agreed[line]:,} of {self.compared[line]:,} days)"

    def _has_its_own(self, line: str) -> bool:
        """Only the nearest month was preceded by contracts that have all expired; a later one
        may hold the candles of a contract that still lives, which no file can show."""
        months = [month for its, month in self.days if its == line]
        nearest = self.days[line, min(months)] if months else Counter()
        return nearest[NO_COPY] > nearest[UNCLEAR]


def whose_candles(store: Store, theirs: Path) -> Ranks:
    """The futures among the answers of ``store``, day by day against FYERS' ``FUTURES`` files
    under ``theirs``. The answers are from the day of its newest list."""
    result, shelf = Ranks(), Shelf(theirs)
    asked = store.newest_list()
    lines: dict[tuple[str, str], list[Instrument]] = defaultdict(list)
    for item in store.instruments(asked) if asked else ():
        if item.kind in FUTURE_KINDS and item.expiry >= asked:
            lines[(item.exchange, item.name)].append(item)
    for line, items in sorted(lines.items()):
        _judge_line(result, store, shelf, line, items, asked)
    return result


def _judge_line(
    result: Ranks,
    store: Store,
    shelf: Shelf,
    line: tuple[str, str],
    items: list[Instrument],
    asked: date,
) -> None:
    ours = {item: found for item in items if (found := dict(_by_day(store, item)))}
    if not ours:
        return
    first, _ = store.reach(items[0].segment)
    files = dict(_files(shelf, line, days_between(first, asked)))
    expired = {
        date.fromisoformat(entry.expiry)
        for held in files.values()
        for entry, _ in held
        if entry.expiry < asked.isoformat()
    }
    if not expired:
        result.without.append(" ".join(line))
        return
    result.has_looked, roll = True, max(expired)
    # The rule of the listing holds for NSE and BSE alone.
    born = {} if line[0] == _MCX else listing_days(expired | {item.expiry for item in items})
    for item, found in ours.items():
        is_shown = False
        _check_alike(result, item, found, files, roll)
        for day in (day for day in found if day <= roll):
            result.contracts.add((*line, item.expiry))
            others = [
                (entry, rows)
                for entry, rows in files.get(day, ())
                if entry.expiry <= roll.isoformat()
            ]
            verdict, whose = _verdict(found[day], others)
            if verdict != COPIED and item.expiry in born and day <= born[item.expiry]:
                verdict = UNBORN
            result.days[" ".join(line), item.expiry.replace(day=1)][verdict] += 1
            if verdict == COPIED and not is_shown and len(result.examples) < _MOST_EXAMPLES:
                is_shown = True
                result.examples.append(f"{line[0]} {line[1]} {item.expiry} holds {whose} on {day}")


def _check_alike(
    result: Ranks,
    item: Instrument,
    found: dict[date, np.ndarray],
    files: dict[date, list[tuple[HeaderInstrument, np.ndarray]]],
    roll: date,
) -> None:
    """The contract's days after the last expiry against its own candles in FYERS' files."""
    for day in (day for day in found if day > roll):
        for entry, theirs in files.get(day, ()):
            if entry.expiry != item.expiry.isoformat():
                continue
            share = _same_share(found[day], theirs)
            if share is not None:
                name = f"{item.exchange} {item.name}"
                result.compared[name] += 1
                result.agreed[name] += share >= SAME


def _verdict(
    ours: np.ndarray, others: Sequence[tuple[HeaderInstrument, np.ndarray]]
) -> tuple[str, str]:
    """Whether the candles of a day are those of a contract that has expired since."""
    if not others:
        return NO_FILE, ""
    shares = [(share, e.symbol) for e, r in others if (share := _same_share(ours, r)) is not None]
    if not shares:
        return TOO_FEW, ""
    best, whose = max(shares)
    if best >= SAME:
        return COPIED, whose
    return (NO_COPY if best <= OTHER else UNCLEAR), whose


def _same_share(ours: np.ndarray, theirs: np.ndarray) -> float | None:
    """How much of a day is the same trades, whatever the factor. ``None``: too little to say.

    Volume decides: the prices of two months move together, their trades do not.
    """
    _, left, right = np.intersect1d(ours["stamp"], theirs["stamp"], return_indices=True)
    a, b = ours[left], theirs[right]
    traded = (a["volume"] > 0) & (b["volume"] > 0) & (a["close"] > 0) & (b["close"] > 0)
    if np.count_nonzero(traded) < LEAST_MINUTES:
        return None
    # A minute in which only one of them traded speaks against it, however few lots it had.
    alike = traded.copy()
    for name, tolerance in (("close", _PRICE_TOLERANCE), ("volume", _VOLUME_TOLERANCE)):
        x, y = a[name].astype(float), b[name].astype(float)
        factor = np.median(x[traded] / y[traded])
        # Both are whole numbers, so after a factor each can be off by half a unit of its own.
        rounding = (1 + factor) / 2
        alike &= np.abs(x - y * factor) <= np.maximum(
            tolerance * np.maximum(x, y * factor), rounding
        )
    # A minute without a trade on either side is no sign of anything.
    return float(np.mean(alike[(a["volume"] > 0) | (b["volume"] > 0)]))


def _by_day(store: Store, item: Instrument) -> Iterator[tuple[date, np.ndarray]]:
    rows = store.rows_of(key_of(item))
    numbers = (rows["stamp"] + OFFSET_SECONDS) // DAY_SECONDS
    for number in np.unique(numbers):
        mine = rows[numbers == number]
        yield ist_day(int(mine["stamp"][0])), mine


def _files(
    shelf: Shelf, line: tuple[str, str], days: Iterable[date]
) -> Iterator[tuple[date, list[tuple[HeaderInstrument, np.ndarray]]]]:
    for day in days:
        try:
            _, held = shelf.read(shelf.path(FUTURES, *line, day))
        except DayFileError:
            continue
        if held:
            yield day, list(held.values())
