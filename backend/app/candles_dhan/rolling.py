"""The second way to an option's last day, when Dhan no longer serves it by contract.

``rollingoption`` knows an expired option by its distance from the money. The strike at a
distance changes as the market moves, so each candle says which strike it was; here every
strike gets back the candles that named it. A minute in which no distance did is unknown.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from app.candles_dhan.answers import STAMP, AnswerError, candles_of
from app.candles_dhan.dayfile import CANDLE, PRICES
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.ist import DAY_SECONDS, day_start

INDEX_REACH = 10
STOCK_REACH = 3
_MOST_RUPEES = 1e9
_PARTS = (("ce", "CE"), ("pe", "PE"))
_LISTS = (STAMP, *PRICES, "volume", "oi")


@dataclass(frozen=True)
class Strikes:
    """The candles of each ``(strike in paise, side)``."""

    rows: dict[tuple[int, str], np.ndarray]
    odd: dict[str, int] = field(default_factory=dict)


def offsets_of(item: Instrument) -> list[int]:
    """The distances Dhan holds, the money first."""
    reach = INDEX_REACH if item.kind == "OPTIDX" else STOCK_REACH
    return [0, *(sign * n for n in range(1, reach + 1) for sign in (1, -1))]


def strikes_of(texts: Iterable[str], day: date) -> Strikes:
    """What the answers of one expiry hold for ``day``, strike by strike."""
    parts: dict[tuple[int, str], list[np.ndarray]] = defaultdict(list)
    odd: Counter[str] = Counter()
    for text in texts:
        for side, body in _bodies(text, odd):
            for strike, rows in _by_strike(body, odd):
                parts[(strike, side)].append(_on(rows, day))
    found = {}
    for place, some in parts.items():
        rows, disagreed = _agreed(np.concatenate(some))
        odd["disagreed"] += disagreed
        if len(rows):
            found[place] = rows
    return Strikes(found, {what: count for what, count in odd.items() if count})


def _bodies(text: str, odd: Counter[str]) -> list[tuple[str, dict]]:
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        odd["unreadable"] += 1
        return []
    data = body.get("data")
    if not isinstance(data, dict) or not any(key in data for key, _ in _PARTS):
        # A refusal has nothing in it; anything else is a form this job does not know.
        odd["unreadable"] += "errorCode" not in body
        return []
    odd["unreadable"] += sum(not isinstance(data.get(key), dict | None) for key, _ in _PARTS)
    return [(side, data[key]) for key, side in _PARTS if isinstance(data.get(key), dict)]


def _by_strike(body: dict, odd: Counter[str]) -> list[tuple[int, np.ndarray]]:
    strikes, stamps = body.get("strike"), body.get(STAMP)
    if not isinstance(strikes, list) or not isinstance(stamps, list):
        odd["unreadable"] += bool(body)
        return []
    places: dict[int, list[int]] = defaultdict(list)
    if len(strikes) != len(stamps):
        odd["unreadable"] += 1
        return []
    for at, strike in enumerate(strikes):
        if type(strike) in (int, float) and 0 < strike < _MOST_RUPEES:
            places[round(strike * 100)].append(at)
        else:
            odd["strike"] += 1
    found = []
    for strike, held in places.items():
        part = {
            name: [body[name][at] for at in held]
            for name in _LISTS
            if isinstance(body.get(name), list) and len(body[name]) == len(strikes)
        }
        try:
            candles = candles_of(part, part.get("oi"))
        except AnswerError:
            odd["unreadable"] += 1
            continue
        odd.update({what: n for what, n in candles.odd.items() if what in ("price", "stamp")})
        found.append((strike, candles.rows))
    return found


def _on(rows: np.ndarray, day: date) -> np.ndarray:
    low = day_start(day)
    return rows[(rows["stamp"] >= low) & (rows["stamp"] < low + DAY_SECONDS)]


def _agreed(rows: np.ndarray) -> tuple[np.ndarray, int]:
    """One candle a minute: two that are the same are one, two that differ are none."""
    unique = np.unique(rows)
    stamps, counts = np.unique(unique["stamp"], return_counts=True)
    single = stamps[counts == 1]
    kept = unique[np.isin(unique["stamp"], single)]
    return kept[np.argsort(kept["stamp"])].astype(CANDLE), int(np.count_nonzero(counts > 1))
