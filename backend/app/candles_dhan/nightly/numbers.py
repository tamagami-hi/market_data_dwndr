"""What a look at a day found, as plain numbers: kept as JSON, and all that the words need."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import fields
from datetime import date

import numpy as np

from app.candles_dhan.nightly.against import Compared, DayAgainst, Group
from app.candles_dhan.nightly.measure import Gap, Measure
from app.candles_dhan.nightly.night import Night

SCHEMA = 2
# Of each kind so many are named; the number says how many there are.
MOST_NAMES = 40
_COUNTS = tuple(one.name for one in fields(Measure) if one.type == "int")


def as_numbers(found: DayAgainst, night: Night, *, look: int, looked_at: float) -> dict:
    """``look``: the how-manieth look at the day it is. ``looked_at``: epoch seconds."""
    groups = {
        group.value: {
            "ready": found.ready.get(group, 0),
            "unfinished": found.unfinished.get(group, []),
            "not_ours": found.not_ours.get(group, []),
            "parts": {
                part.value: _part(one)
                for (whose, part), one in found.parts.items()
                if whose is group and _has_something(one)
            },
        }
        for group in Group
    }
    expiring = found.expiring
    return {
        "schema": SCHEMA,
        "day": f"{found.day}",
        "look": look,
        "looked_at": looked_at,
        "groups": groups,
        "expiring": {
            "both": expiring.both,
            "only_ours": expiring.only_ours,
            "only_theirs": _named(expiring.only_theirs),
            "awaited": expiring.awaited,
            "listed": night.expired,
            "unserved": _named(night.unserved),
            "before_lists": night.is_before_the_lists,
        },
        "not_listed": _named(found.not_listed),
        "not_at_fyers": _named(found.not_at_fyers),
        "levels": dict(sorted(found.levels.items())),
        "same_files": found.same_files,
        "findings": _named(found.findings),
        "unreadable": _named(found.unreadable),
        "night": {
            "upto": night.upto,
            "with_mcx": night.with_mcx,
            "waiting": _named(night.waiting),
            "lacking": _named(night.lacking),
            "notes": _named(night.notes),
            "seconds": round(night.seconds),
        },
    }


def is_complete(kept: dict) -> bool:
    """Whether another look could find nothing more: all is there on both sides."""
    groups = kept["groups"].values()
    return (
        kept["night"]["with_mcx"]
        and not kept["night"]["waiting"]["count"]
        and not kept["expiring"]["awaited"]
        and not kept["unreadable"]["count"]
        and not any(group["unfinished"] or group["not_ours"] for group in groups)
    )


def day_of(kept: dict) -> date:
    return date.fromisoformat(kept["day"])


def _has_something(one: Compared) -> bool:
    return bool(
        one.measure.contracts
        or one.only_ours
        or one.only_theirs
        or one.only_quiet
        or one.not_answered
        or one.not_listed
        or one.too_old
    )


def _part(one: Compared) -> dict:
    found = one.measure
    paise, percent = found.typical()
    return {
        **{name: getattr(found, name) for name in _COUNTS},
        "typical_paise": paise,
        "typical_percent": percent,
        "widest": _gap(found.widest),
        "farthest": _gap(found.farthest),
        "late_typical": _of(found.late_percent, np.median),
        "late_most": _of(found.late_percent, np.max),
        "alone_ours": _named(one.only_ours),
        "alone_theirs": _named(one.only_theirs),
        "alone_quiet": one.only_quiet,
        "lacking_minutes": one.lacking_minutes,
        "lacking_busy": _named(one.lacking_busy),
        "not_answered": one.not_answered,
        "not_listed": _named(one.not_listed),
        "too_old": one.too_old,
    }


def _gap(gap: Gap | None) -> dict | None:
    if gap is None:
        return None
    return {
        "symbol": gap.symbol,
        "stamp": gap.stamp,
        "ours": gap.ours,
        "theirs": gap.theirs,
        "paise": gap.paise,
        "percent": gap.percent,
    }


def _named(some: Iterable[str]) -> dict:
    names = list(some)
    return {"count": len(names), "names": names[:MOST_NAMES]}


def _of(some: tuple[np.ndarray, ...], how) -> float:
    together = np.concatenate(some) if some else np.empty(0)
    return float(how(together)) if len(together) else 0.0
