"""All days so far: the running table, and what is in the way of the handover.

A limit here is the builder's proposal for "close enough", not the operator's word. Each line
says the number itself, so that it can be judged anew.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from datetime import date

from app.candles_dhan.nightly.against import Group
from app.candles_dhan.nightly.numbers import day_of, is_complete
from app.candles_dhan.nightly.words import has_volume, percent, share, some, volume_share

# The first monthly expiry both sources hold. Whether Dhan still serves a contract on its
# last evening shows then.
FIRST_EXPIRY = date(2026, 12, 29)
# So many closes, and as many of the days' highs, lows and last prices, may be far apart
# (``against.FAR``).
MOST_FAR = 0.01
# So much of the minutes with a trade may be missing at Dhan.
MOST_MINUTES_MISSING = 0.001
# So many contracts may have another high or low of the day. Of a few contracts one tick would
# be a large share, so there only what is far apart counts.
LEAST_SAME_DAYS = 0.95
ENOUGH_FOR_A_SHARE = 20
# By so much the volume may be another one.
MOST_VOLUME_APART = 0.02
_SHOWN = 6
# No measurement settles these: the operator and StrategySpace do.
KNOWN = (
    "To decide: no candles from 15:30 to 15:39 for shares and some indices",
    "To decide: the open of a minute means something else at Dhan",
)

_Check = Callable[[dict], str | None]


def standing(days: Sequence[dict]) -> list[str]:
    """What is in the way, the measured first. ``days``: the last look at each day."""
    ordered = sorted(days, key=day_of)
    if not ordered:
        return ["No day has been compared yet", *KNOWN]
    found = [line for line in (*_of_the_nights(ordered), *_of_the_parts(ordered)) if line]
    return [*(found or ["Nothing in the numbers"]), *_expiry(ordered), *KNOWN]


def table(days: Sequence[dict]) -> str:
    """The closes that are the same, by group and day, as Markdown. A star: not finished."""
    ordered = sorted(days, key=day_of)
    rows = [
        ["Closes the same", *map(_when, ordered)],
        ["---", *("---:" for _ in ordered)],
        *([group.value, *(_closes(kept, group) for kept in ordered)] for group in Group),
    ]
    return "\n".join(f"| {' | '.join(cells)} |" for cells in rows)


def _when(kept: dict) -> str:
    return f"{day_of(kept).day} {day_of(kept):%b}"


def _closes(kept: dict, group: Group) -> str:
    found = kept["groups"][group.value]
    parts = found["parts"].values()
    minutes = sum(one["minutes"] for one in parts)
    if not minutes:
        return "–"
    is_part = bool(found["unfinished"] or found["not_ours"])
    return share(sum(one["same_close"] for one in parts), minutes) + "*" * is_part


# --- what is measured --------------------------------------------------------------------------


def _of_the_nights(ordered: Sequence[dict]) -> Iterator[str]:
    open_days = [_when(kept) for kept in ordered if not is_complete(kept)]
    if open_days:
        yield f"Not compared in full yet: {', '.join(open_days)}"
    unasked = [(_when(kept), _not_answered(kept)) for kept in ordered]
    if some_days := [f"{when} {count:,}" for when, count in unasked if count]:
        days = ", ".join(some_days)
        yield (
            f"Not compared, for Dhan has not answered for them yet: {days} contracts (far "
            "expiries are asked once a week)"
        )
    for kept in ordered:
        waiting = kept["night"]["waiting"]
        if waiting["count"]:
            shown = "; ".join(waiting["names"][:2])
            yield f"{_when(kept)}: {waiting['count']:,} files were not written ({shown})"
        if kept["levels"]:
            names = list(kept["levels"])
            yield f"{_when(kept)}: far apart all day: {some(names, len(names))}"
        for what, found in (
            ("files cannot be read", kept["unreadable"]),
            ("chains and lists of contracts are not alike", kept["findings"]),
        ):
            if found["count"]:
                shown = "; ".join(found["names"][:2])
                yield f"{_when(kept)}: {found['count']:,} {what} ({shown})"


def _not_answered(kept: dict) -> int:
    groups = kept["groups"].values()
    return sum(one["not_answered"] for group in groups for one in group["parts"].values())


def _of_the_parts(ordered: Sequence[dict]) -> Iterator[str]:
    """One line for each kind of trouble, with the days and groups that have it."""
    parts = [
        (f"{_when(kept)} {name} {part}", one, has_volume(name, part))
        for kept in ordered
        for name, group in kept["groups"].items()
        for part, one in group["parts"].items()
    ]
    for title, check in _CHECKS:
        found = [
            f"{where}: {words}"
            for where, one, is_traded in parts
            if (is_traded or check is not _volume) and (words := check(one)) is not None
        ]
        if found:
            more = f" and {len(found) - _SHOWN} more" if len(found) > _SHOWN else ""
            yield f"{title}: {'; '.join(found[:_SHOWN])}{more}"


def _alone(one: dict) -> str | None:
    """Those that traded much, and those Dhan does not list."""
    found = [one["lacking_busy"], one["not_listed"]]
    count = sum(each["count"] for each in found)
    names = [name for each in found for name in each["names"]]
    return f"{count:,} ({some(names, count)})" if count else None


def _missing(one: dict) -> str | None:
    count = one["only_theirs"] + one["lacking_minutes"]
    return f"{count:,}" if count > MOST_MINUTES_MISSING * one["minutes"] else None


def _far(one: dict) -> str | None:
    is_many = one["far_closes"] > MOST_FAR * one["minutes"]
    return percent(100 * one["far_closes"] / one["minutes"]) if is_many else None


def _last_far(one: dict) -> str | None:
    """Where Dhan's last minute holds more trades, its last price is the later one. The report
    counts these; they are no gap of Dhan's."""
    count = one["far_lasts"] - one["fuller_lasts"]
    return f"{count:,} of {one['days']:,}" if count > MOST_FAR * one["days"] else None


def _high_low_far(one: dict) -> str | None:
    is_many = one["far_highs_lows"] > MOST_FAR * one["days"]
    return f"{one['far_highs_lows']:,} of {one['days']:,}" if is_many else None


def _high_low(one: dict) -> str | None:
    least, days = min(one["same_high"], one["same_low"]), one["days"]
    is_low = days >= ENOUGH_FOR_A_SHARE and least < LEAST_SAME_DAYS * days
    return share(least, days) if is_low else None


def _volume(one: dict) -> str | None:
    ours, theirs = one["volume_ours"], one["volume_theirs"]
    is_apart = abs(ours - theirs) > MOST_VOLUME_APART * theirs
    return f"{volume_share(ours, theirs)} of FYERS'" if theirs and is_apart else None


_CHECKS: tuple[tuple[str, _Check], ...] = (
    ("Dhan has nothing of these, and they traded", _alone),
    ("Minutes with a trade that Dhan lacks", _missing),
    ("Closes that are far apart, over 1 in 100", _far),
    ("Last prices of the day that are far apart, over 1 in 100, though not later", _last_far),
    ("The day's high or low is far apart, over 1 in 100", _high_low_far),
    ("The day's high or low is the same in only", _high_low),
    ("Volume over 2 in 100 apart", _volume),
)


def _expiry(ordered: Sequence[dict]) -> Iterator[str]:
    if not any(day_of(kept) >= FIRST_EXPIRY for kept in ordered):
        yield "The first expiry evening, Tuesday 29 December, is still to come"
    for kept in ordered:
        found = kept["expiring"]
        if count := found["unserved"]["count"]:
            names = some(found["unserved"]["names"], count)
            yield (
                f"{_when(kept)}: Dhan did not serve {count:,} of {found['listed']:,} contracts "
                f"to their last day ({names})"
            )
        if count := found["only_theirs"]["count"]:
            names = some(found["only_theirs"]["names"], count)
            yield f"{_when(kept)}: Dhan lacks {count:,} contracts that expired ({names})"
        if awaited := found["awaited"]:
            names = some(awaited, len(awaited))
            yield f"{_when(kept)}: what expired is not in FYERS' files yet ({names})"
