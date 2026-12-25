"""What is still missing of the futures: named on the disk in full, and in the report in short."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

from app.candles_dhan.added import FROM_DHAN, Added
from app.candles_dhan.files import read_json, write_json
from app.candles_dhan.store import STATE

NOT_IN_FILES = STATE / "futures-not-in-files.json"


def write_missing(
    root: Path,
    session: date,
    live: Sequence[str],
    not_given: Mapping[str, Sequence[str]],
    silent: Sequence[str],
    added: Added,
) -> None:
    """``not_given``: by symbol, the stretches of days Dhan gave no candle for. ``silent``: the
    futures it gave none for at all. ``not_added`` is for now, ``not_its_own`` for good. What a
    contract still lacks when it expires stays named."""
    path = root / NOT_IN_FILES
    known = read_json(path) or {}
    not_own = known.get("not_its_own", {})
    not_added = _unless_added(root, known.get("not_added", {})) if added.is_cut_short else {}
    for symbol, days in added.refused.items():
        never = added.never.get(symbol, set())
        for into, some in ((not_own, never), (not_added, days.keys() - never)):
            if some:
                into[symbol] = into.get(symbol, {}) | {f"{day}": days[day] for day in some}
    gone = {s: days for s, days in known.get("not_given", {}).items() if s not in live}
    write_json(
        path,
        {
            "session": f"{session}",
            "not_given": dict(sorted(not_given.items())),
            "no_candle_at_all": sorted(silent),
            "not_added": _in_order(not_added),
            "not_its_own": _in_order(not_own),
            "never_given": dict(sorted({**known.get("never_given", {}), **gone}.items())),
        },
    )


def _unless_added(root: Path, named: Mapping[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """What was named before an evening that did not come to every day again."""
    done = read_json(root / FROM_DHAN) or {}
    left = {
        s: {d: why for d, why in days.items() if d not in done.get(s, ())}
        for s, days in named.items()
    }
    return {symbol: days for symbol, days in left.items() if days}


def _in_order(named: Mapping[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    return {symbol: dict(sorted(days.items())) for symbol, days in sorted(named.items())}


def notes_of(lacking: Mapping[object, Sequence[date]], silent: int, added: Added) -> list[str]:
    found = []
    if added.days:
        rest = "; the rest on the next evenings" if added.is_cut_short else ""
        found.append(
            f"futures: {_count(added.days)} were added to FYERS' files, "
            f"listed in {FROM_DHAN.as_posix()}{rest}"
        )
    if lacking:
        none = f" ({silent:,} futures have no candle at all)" if silent else ""
        found.append(
            f"futures: Dhan has not given {_count(lacking)}{none}; they are asked for again "
            f"every evening and named in {NOT_IN_FILES.as_posix()}"
        )
    if added.refused:
        found.append(
            f"futures: {_count(added.refused)} are not added to the files; each is named with "
            f"the reason in {NOT_IN_FILES.as_posix()}"
        )
    return found


def _count(days: Mapping[object, Sequence[date] | Mapping[date, str]]) -> str:
    return f"{sum(map(len, days.values())):,} days of {len(days):,} contracts"
