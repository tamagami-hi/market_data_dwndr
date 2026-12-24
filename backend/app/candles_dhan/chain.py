"""One expiry's chain on one day: which strikes, which money, which candles.

The rules are those of StrategySpace's ``tools/fyers/chain.py``: a strike is on the axis if
it had traded by the day's first spot candle, the axis is the 50 such strikes either side of
the money, and the money is the strike nearest to the spot's first open.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

STRIKES_PER_SIDE = 50


@dataclass(frozen=True)
class Leg:
    """One listed contract: its first candle ever, and the day's candles."""

    strike_paise: int
    side: str
    first_stamp: int | None
    rows: np.ndarray


@dataclass(frozen=True)
class Axis:
    atm: int
    strikes: tuple[int, ...]
    calls: tuple[np.ndarray | None, ...]
    puts: tuple[np.ndarray | None, ...]

    @property
    def has_candles(self) -> bool:
        return any(rows is not None and len(rows) for rows in (*self.calls, *self.puts))


def axis_of(spot: np.ndarray, legs: Sequence[Leg]) -> Axis | None:
    """``None`` when no strike had traded by the first spot candle."""
    opened, money = int(spot["stamp"][0]), int(spot["open"][0])
    listed = [leg for leg in legs if leg.first_stamp is not None and leg.first_stamp <= opened]
    if not listed:
        return None
    atm, strikes = window(sorted({leg.strike_paise for leg in listed}), money)
    sides: Mapping[str, dict[int, np.ndarray]] = {"CE": {}, "PE": {}}
    for leg in listed:
        sides[leg.side][leg.strike_paise] = leg.rows
    return Axis(
        atm,
        strikes,
        tuple(sides["CE"].get(strike) for strike in strikes),
        tuple(sides["PE"].get(strike) for strike in strikes),
    )


def window(strikes: Sequence[int], money: int) -> tuple[int, tuple[int, ...]]:
    """The strike nearest to the money (the upper of two) and those around it."""
    at = bisect_left(strikes, money)
    if 0 < at < len(strikes) and strikes[at] - money > money - strikes[at - 1]:
        at -= 1
    at = min(at, len(strikes) - 1)
    low = max(0, at - STRIKES_PER_SIDE)
    return strikes[at], tuple(strikes[low : at + STRIKES_PER_SIDE + 1])
