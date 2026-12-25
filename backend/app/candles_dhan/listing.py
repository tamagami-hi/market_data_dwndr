"""Since when a future of NSE or BSE exists, from the expiries of its underlying."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta


def listing_days(expiries: Iterable[date]) -> dict[date, date]:
    """For the last expiry of each month, the day after which its future is its own.

    A future is listed three months ahead, when the month before the first of them expires.
    FYERS' rule (``tools/fyers/chain.listings``): older candles under it are another's.
    """
    monthly = {(day.year, day.month): day for day in sorted(expiries)}
    found = {}
    for expiry in monthly.values():
        before = [_month_back(expiry, count) for count in (3, 2, 1)]
        gaps = [month for month in before if month not in monthly]
        opened = date(*gaps[-1], 1) - timedelta(days=1) if gaps else None
        found[expiry] = opened or monthly[before[0]]
    return found


def _month_back(day: date, count: int) -> tuple[int, int]:
    index = day.year * 12 + day.month - 1 - count
    return index // 12, index % 12 + 1
