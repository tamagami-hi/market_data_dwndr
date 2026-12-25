"""How far two sources are apart on the same contracts of one day.

Everything of a file is measured at once: a minute of a contract is one number, so the
minutes both sides have are an intersection, and a day's high is the maximum of a stretch.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields

import numpy as np

from app.candles_dhan.dayfile import CANDLE, FLAG_OI, PRICES

Rows = Mapping[str, np.ndarray]
# From when to when, in epoch seconds: the second is the first moment after the session.
Window = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Far:
    """A gap counts as far if it is over both: a tick is much of a cheap option's price, and
    a rupee is nothing on an index."""

    percent: float
    paise: int


NEVER_FAR = Far(float("inf"), 0)

_STAMP_BITS = 32


@dataclass(frozen=True, slots=True)
class Gap:
    """One minute's close on both sides, in paise."""

    symbol: str
    stamp: int
    ours: int
    theirs: int

    @property
    def paise(self) -> int:
        return abs(self.ours - self.theirs)

    @property
    def percent(self) -> float:
        return 100 * self.paise / self.theirs if self.theirs else 0.0


@dataclass(frozen=True)
class Measure:
    """Counts that can be added up, and the gaps of every close that is not the same."""

    contracts: int = 0
    minutes: int = 0
    same_close: int = 0
    same_four: int = 0
    same_volume: int = 0
    with_oi: int = 0
    same_oi: int = 0
    # Of the contracts with candles in the session on both sides.
    days: int = 0
    same_high: int = 0
    same_low: int = 0
    same_last: int = 0
    volume_ours: int = 0
    volume_theirs: int = 0
    # Closes, and last prices of the day, that are far apart; and of those last prices the ones
    # where our side of the same last minute holds more volume: it ends with trades the other
    # side lacks.
    far_closes: int = 0
    far_lasts: int = 0
    fuller_lasts: int = 0
    # Contracts whose high or low of the day is far apart.
    far_highs_lows: int = 0
    # Minutes that one side alone has, with a trade and without one.
    only_ours: int = 0
    only_ours_quiet: int = 0
    only_theirs: int = 0
    only_theirs_quiet: int = 0
    # Opens that differ, and those of them where ours is the close of the minute before.
    other_open: int = 0
    carried_open: int = 0
    # After the session's end: contracts and minutes of each side, and FYERS' volume there.
    late_ours: int = 0
    late_theirs: int = 0
    late_contracts: int = 0
    late_volume: int = 0
    late_day_volume: int = 0
    paise: tuple[np.ndarray, ...] = field(default=(), repr=False)
    percent: tuple[np.ndarray, ...] = field(default=(), repr=False)
    # By how much of a per cent the last price moves in the minutes after the session.
    late_percent: tuple[np.ndarray, ...] = field(default=(), repr=False)
    # The widest gap in rupees, and the widest in per cent.
    widest: Gap | None = None
    farthest: Gap | None = None

    def __add__(self, other: Measure) -> Measure:
        together = {
            one.name: getattr(self, one.name) + getattr(other, one.name)
            for one in fields(self)
            if one.name not in ("widest", "farthest")
        }
        return Measure(
            **together,
            widest=_larger(self.widest, other.widest, "paise"),
            farthest=_larger(self.farthest, other.farthest, "percent"),
        )

    def typical(self) -> tuple[float, float]:
        """The middle one of the gaps, in paise and in per cent: 0 if there is none."""
        return _middle(self.paise), _middle(self.percent)


def _larger(one: Gap | None, other: Gap | None, by: str) -> Gap | None:
    found = [gap for gap in (one, other) if gap is not None]
    return max(found, key=lambda gap: getattr(gap, by), default=None)


def _middle(some: Sequence[np.ndarray]) -> float:
    together = np.concatenate(some) if some else np.empty(0)
    return float(np.median(together)) if len(together) else 0.0


@dataclass(frozen=True)
class _Side:
    """The candles of all contracts in one row: ``of`` says whose each is."""

    rows: np.ndarray
    of: np.ndarray

    @property
    def keys(self) -> np.ndarray:
        return (self.of << _STAMP_BITS) | self.rows["stamp"]

    def where(self, chosen: np.ndarray) -> _Side:
        return _Side(self.rows[chosen], self.of[chosen])

    def starts(self) -> np.ndarray:
        """Where each contract's stretch begins."""
        return np.flatnonzero(np.diff(self.of, prepend=-1))


def measure(
    ours: Rows, theirs: Rows, window: Window | None = None, far: Far = NEVER_FAR
) -> Measure:
    """The contracts that both sides hold. Outside the ``window`` nothing is compared; what
    comes after it is counted apart."""
    symbols = sorted(ours.keys() & theirs.keys())
    if not symbols:
        return Measure()
    left, right = _side(ours, symbols), _side(theirs, symbols)
    late = {}
    if window is not None:
        late = _late(left, right, window)
        left, right = (_inside(side, window) for side in (left, right))
    _, a, b = np.intersect1d(left.keys, right.keys, assume_unique=True, return_indices=True)
    mine, others = left.rows[a], right.rows[b]
    return Measure(
        contracts=len(symbols),
        **_minutes(mine, others),
        **_alone("only_ours", left, a),
        **_alone("only_theirs", right, b),
        **_opens(left, right, a, b),
        **_days(left, right, far),
        **_gaps(symbols, left.of[a], mine, others, far),
        **late,
    )


def _side(rows: Rows, symbols: Sequence[str]) -> _Side:
    found = [rows[symbol] for symbol in symbols]
    sizes = [len(one) for one in found]
    together = np.concatenate(found) if any(sizes) else np.empty(0, CANDLE)
    return _Side(together, np.repeat(np.arange(len(symbols), dtype="<i8"), sizes))


def _inside(side: _Side, window: Window) -> _Side:
    first, end = window
    return side.where((side.rows["stamp"] >= first) & (side.rows["stamp"] < end))


def _count(found: np.ndarray) -> int:
    return int(np.count_nonzero(found))


def _minutes(mine: np.ndarray, others: np.ndarray) -> dict[str, int]:
    both_oi = (mine["flags"] & others["flags"] & FLAG_OI) != 0
    return {
        "minutes": len(mine),
        "same_close": _count(mine["close"] == others["close"]),
        "same_four": _count(np.all([mine[p] == others[p] for p in PRICES], axis=0)),
        "same_volume": _count(mine["volume"] == others["volume"]),
        "with_oi": _count(both_oi),
        "same_oi": _count(both_oi & (mine["oi"] == others["oi"])),
    }


def _alone(name: str, side: _Side, shared: np.ndarray) -> dict[str, int]:
    alone = np.delete(side.rows["volume"], shared)
    quiet = _count(alone == 0)
    return {name: len(alone) - quiet, f"{name}_quiet": quiet}


def _opens(left: _Side, right: _Side, a: np.ndarray, b: np.ndarray) -> dict[str, int]:
    before, others_before = _close_before(left)[a], _close_before(right)[b]
    mine, others = left.rows["open"][a], right.rows["open"][b]
    other = mine != others
    carried = other & (mine == before) & (others != others_before)
    return {"other_open": _count(other), "carried_open": _count(carried)}


def _close_before(side: _Side) -> np.ndarray:
    """For each candle the close of the one before it on that day, or -1."""
    before = np.full(len(side.rows), -1, dtype="<i8")
    before[1:] = side.rows["close"][:-1]
    before[side.starts()] = -1
    return before


def _days(left: _Side, right: _Side, far: Far) -> dict[str, int]:
    """Each contract's high, low and last price of the day, on both sides."""
    (whose, *mine), (whose_too, *others) = (_day_values(side) for side in (left, right))
    _, a, b = np.intersect1d(whose, whose_too, assume_unique=True, return_indices=True)
    same = [_count(one[a] == other[b]) for one, other in zip(mine[:3], others[:3], strict=True)]
    volumes = [int(one[at].sum()) for one, at in ((mine[3], a), (others[3], b))]
    names = ("same_high", "same_low", "same_last", "volume_ours", "volume_theirs")
    is_high_far, is_low_far, is_last_far = (
        _are_far(one[a], other[b], far) for one, other in zip(mine[:3], others[:3], strict=True)
    )
    is_fuller = (mine[5][a] == others[5][b]) & (mine[4][a] > others[4][b])
    return {
        "days": len(a),
        **dict(zip(names, (*same, *volumes), strict=True)),
        "far_lasts": _count(is_last_far),
        "fuller_lasts": _count(is_last_far & is_fuller),
        "far_highs_lows": _count(is_high_far | is_low_far),
    }


def _are_far(ours: np.ndarray, theirs: np.ndarray, far: Far) -> np.ndarray:
    return (_percent(ours, theirs) > far.percent) & (np.abs(ours - theirs) > far.paise)


def _percent(ours: np.ndarray, theirs: np.ndarray) -> np.ndarray:
    apart = 100.0 * np.abs(ours - theirs)
    return np.divide(apart, theirs, out=np.zeros(len(apart)), where=theirs > 0)


def _day_values(side: _Side) -> tuple[np.ndarray, ...]:
    """Whose, and of each: the high, the low, the last price, the volume of the day, that of
    its last minute, and when that was."""
    starts, rows = side.starts(), side.rows
    if not len(starts):
        nothing = np.empty(0, "<i8")
        return (nothing,) * 7
    ends = np.append(starts[1:], len(rows)) - 1
    return (
        side.of[starts],
        np.maximum.reduceat(rows["high"], starts),
        np.minimum.reduceat(rows["low"], starts),
        rows["close"][ends],
        np.add.reduceat(rows["volume"].astype("<i8"), starts),
        rows["volume"][ends],
        rows["stamp"][ends],
    )


def _gaps(
    symbols: Sequence[str], whose: np.ndarray, mine: np.ndarray, others: np.ndarray, far: Far
) -> dict[str, object]:
    apart = np.flatnonzero(mine["close"] != others["close"])
    if not len(apart):
        return {}
    ours, theirs = mine["close"][apart], others["close"][apart]
    paise, percent = np.abs(ours - theirs), _percent(ours, theirs)

    def gap(place: int) -> Gap:
        at = apart[place]
        stamp = int(mine["stamp"][at])
        return Gap(symbols[int(whose[at])], stamp, int(ours[place]), int(theirs[place]))

    return {
        "paise": (paise.astype("<f8"),),
        "percent": (percent,),
        "far_closes": _count(_are_far(ours, theirs, far)),
        "widest": gap(int(np.argmax(paise))),
        "farthest": gap(int(np.argmax(percent))),
    }


def _late(left: _Side, right: _Side, window: Window) -> dict[str, object]:
    """The minutes after the session: what they hold on FYERS' side, for Dhan has had none."""
    end = window[1]
    mine, others = (side.where(side.rows["stamp"] >= end) for side in (left, right))
    if not len(others.rows):
        return {"late_ours": len(mine.rows)}
    whose = np.unique(others.of)
    in_day = _inside(right, window)
    in_day = in_day.where(np.isin(in_day.of, whose))
    of, _, _, last, traded, *_ = _day_values(in_day)
    late_of, _, _, late_last, *_ = _day_values(others)
    _, a, b = np.intersect1d(of, late_of, assume_unique=True, return_indices=True)
    late_volume = int(others.rows["volume"].sum())
    return {
        "late_ours": len(mine.rows),
        "late_theirs": len(others.rows),
        "late_contracts": len(whose),
        "late_volume": late_volume,
        "late_day_volume": late_volume + int(traded.sum()),
        "late_percent": (_percent(late_last[b], last[a]),),
    }
