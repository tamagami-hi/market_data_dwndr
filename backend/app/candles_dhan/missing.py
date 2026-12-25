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
    futures it gave none for at all. What a contract still lacks when it expires stays named."""
    path = root / NOT_IN_FILES
    known = read_json(path) or {}
    gone = {s: days for s, days in known.get("not_given", {}).items() if s not in live}
    write_json(
        path,
        {
            "session": f"{session}",
            "not_given": dict(sorted(not_given.items())),
            "no_candle_at_all": sorted(silent),
            "not_added": {
                symbol: {f"{day}": why for day, why in sorted(days.items())}
                for symbol, days in sorted(added.refused.items())
            },
            "never_given": dict(sorted({**known.get("never_given", {}), **gone}.items())),
        },
    )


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
