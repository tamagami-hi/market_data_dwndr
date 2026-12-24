"""Dhan's candle answers: parallel lists, read into candles with paise and flags.

Nothing is repaired. A candle whose price is not a whole number of paise, or whose stamp
is not on a minute, is left out and counted; a count that is no count is unknown.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from app.candles_dhan.dayfile import (
    CANDLE,
    FLAG_OI,
    FLAG_PRESENT,
    FLAG_VOLUME,
    PRICES,
)
from app.candles_dhan.ist import MINUTE

STAMP = "timestamp"
OPEN_INTEREST = "open_interest"
# Above this a price in rupees cannot be told to the paisa in a float.
_MAX_RUPEES = 1e12
_MAX_COUNT = 2**53
# The year 5138: anything later is milliseconds or worse.
_MAX_STAMP = 1e11


class AnswerError(Exception):
    """The answer's lists are not one candle a place."""


@dataclass(frozen=True)
class Candles:
    rows: np.ndarray
    # How many candles were left out, by what was odd about them.
    odd: dict[str, int] = field(default_factory=dict)


def read_candles(text: str, *, has_oi: bool) -> Candles:
    """``has_oi``: the instrument is a contract. Dhan sends zeros for any other."""
    try:
        body = json.loads(text)
    except ValueError as exc:
        raise AnswerError("the answer is not JSON") from exc
    if not isinstance(body, dict):
        raise AnswerError("the answer is not an object")
    return candles_of(body, body.get(OPEN_INTEREST) if has_oi else None)


def candles_of(body: dict, interest: object) -> Candles:
    """``interest``: the open interest list, or anything else when it is unknown."""
    stamps = _listed(body, STAMP, None)
    size = len(stamps)
    prices = {name: _numbers(_listed(body, name, size)) for name in PRICES} if size else {}
    if not size:
        return Candles(np.empty(0, CANDLE))
    rows = np.zeros(size, CANDLE)
    odd: Counter[str] = Counter()

    seconds = _numbers(stamps)
    on_minute = np.isfinite(seconds) & (seconds > 0) & (seconds % MINUTE == 0)
    on_minute &= np.where(on_minute, seconds, 0) < _MAX_STAMP
    rows["stamp"] = np.where(on_minute, seconds, 0)
    odd["stamp"] = int(np.count_nonzero(~on_minute))

    priced = np.ones(size, bool)
    for name, rupees in prices.items():
        paise, whole = _paise(rupees)
        rows[name] = paise
        priced &= whole
    odd["price"] = int(np.count_nonzero(on_minute & ~priced))
    rows["flags"] = FLAG_PRESENT

    _put_count(rows, "volume", FLAG_VOLUME, body.get("volume"))
    _put_count(rows, "oi", FLAG_OI, interest)

    kept = rows[on_minute & priced]
    unique, first = np.unique(kept["stamp"], return_index=True)
    odd["repeated"] = len(kept) - len(unique)
    return Candles(kept[first], {what: n for what, n in odd.items() if n})


def _listed(body: dict, name: str, size: int | None) -> list:
    values = body.get(name)
    if not isinstance(values, list) or (size is not None and len(values) != size):
        raise AnswerError(f"the answer's {name} is not a list of its candles")
    return values


def _numbers(values: list) -> np.ndarray:
    """The values as floats, with anything that is not a number as NaN."""
    if set(map(type, values)) <= {int, float}:
        try:
            return np.array(values, dtype=np.float64)
        except OverflowError:
            pass  # one of them is an integer no float can hold
    return np.array([v if _is_number(v) else math.nan for v in values], dtype=np.float64)


def _is_number(value: object) -> bool:
    return type(value) is float or (type(value) is int and abs(value) < _MAX_COUNT)


def _paise(rupees: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    sane = np.isfinite(rupees) & (rupees >= 0) & (rupees < _MAX_RUPEES)
    paise = np.rint(np.where(sane, rupees, 0) * 100)
    whole = sane & (paise / 100 == rupees)
    return np.where(whole, paise, 0).astype(np.int64), whole


def _put_count(rows: np.ndarray, name: str, flag: int, values: object) -> None:
    if not isinstance(values, list) or len(values) != len(rows):
        return
    counts = _numbers(values)
    known = np.isfinite(counts) & (counts >= 0) & (counts < _MAX_COUNT)
    known &= np.where(known, counts, 0) == np.rint(np.where(known, counts, 0))
    rows[name] = np.where(known, counts, 0).astype(np.uint64)
    rows["flags"] |= np.where(known, flag, 0).astype(np.uint8)
