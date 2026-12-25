"""The report of a look, in words short enough for a phone. It needs only the kept numbers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from app.candles_dhan.ist import ist_time
from app.candles_dhan.nightly.against import Group, Part
from app.candles_dhan.nightly.numbers import day_of

_SHOWN = 3
_PRICE, _FUTURES, _OPTIONS = (part.value for part in Part)
_ORDER = (_PRICE, _FUTURES, _OPTIONS)
_SHARES = (Group.STOCKS.value, Group.CASH.value)


def report(kept: dict, standing: Sequence[str], table: str) -> str:
    """``standing``: what is in the way of the handover. ``table``: all days so far."""
    lines = [
        f"**Dhan against FYERS: {_long(day_of(kept))}**",
        f"Look {kept['look']}, {_moment(ist_time(kept['looked_at']))}. {_unfinished(kept)}",
        f"In the way of 4 January: {_many(len(standing), 'point')}, listed at the end.",
    ]
    for group in Group:
        lines += _group(group.value, kept["groups"][group.value])
    lines += ["", "**Known points**", *(f"- {one}" for one in _known(kept))]
    if others := _others(kept):
        lines += ["", "**Also seen**", *(f"- {one}" for one in others)]
    lines += ["", "**In the way of 4 January**", *(f"- {one}" for one in standing)]
    return "\n".join([*lines, "", table]).rstrip() + "\n"


# --- a group ------------------------------------------------------------------------------------


def _group(name: str, group: dict) -> list[str]:
    every = {part: group["parts"][part] for part in _ORDER if part in group["parts"]}
    parts = {part: one for part, one in every.items() if one["minutes"]}
    if not parts:
        alone = _alone(every, group) if every or group["not_ours"] else []
        return ["", f"**{name}**", "- Nothing to compare", *alone] if alone else []
    lines = [f"- {_part(name, part, one)}" for part, one in parts.items()]
    lines.append(f"- All four prices the same: {_each(parts, 'same_four', 'minutes')}")
    values = [_together(parts, what) for what in ("same_high", "same_low", "same_last")]
    lines.append(f"- The day's high, low and last the same: {', '.join(values)}")
    lines += _volume(name, parts)
    lines += _alone(every, group)
    return ["", f"**{name}**", *lines]


def _part(name: str, part: str, one: dict) -> str:
    """How many closes are the same, and how far apart the others are."""
    what = {_PRICE: "Price", _FUTURES: "Futures", _OPTIONS: "Options"}[part]
    if one["contracts"] > 1:
        what += f" ({one['contracts']:,})"
    if one["widest"] is None:
        return f"{what}: every close the same"
    widest, farthest = one["widest"], one["farthest"]
    words = (
        f"{what}: {share(one['same_close'], one['minutes'])} of the closes the same. Else "
        f"typically {rupees(one['typical_paise'])} ({percent(one['typical_percent'])}), worst "
        f"{rupees(widest['paise'])} ({percent(widest['percent'])}), {_where(widest)}"
    )
    if farthest["percent"] > widest["percent"]:
        words += (
            f"; in per cent {percent(farthest['percent'])} ({rupees(farthest['paise'])}), "
            f"{_where(farthest)}"
        )
    return words


def _each(parts: dict[str, dict], what: str, of: str) -> str:
    found = [(part, share(one[what], one[of])) for part, one in parts.items()]
    if len(found) == 1:
        return found[0][1]
    return ", ".join(f"{part} {value}" for part, value in found)


def _together(parts: dict[str, dict], what: str) -> str:
    return share(
        sum(one[what] for one in parts.values()), sum(one["days"] for one in parts.values())
    )


def _volume(name: str, parts: dict[str, dict]) -> list[str]:
    """An index has no volume of its own, and a share has no open interest."""
    traded = [one for part, one in parts.items() if has_volume(name, part)]
    ours, theirs = (sum(one[side] for one in traded) for side in ("volume_ours", "volume_theirs"))
    with_oi = sum(one["with_oi"] for one in parts.values())
    words = [f"Volume: {volume_share(ours, theirs)} of FYERS'"] if theirs else []
    if with_oi:
        same = sum(one["same_oi"] for one in parts.values())
        words.append(f"Open interest the same: {share(same, with_oi)} of the minutes")
    return [f"- {'. '.join(words)}"] if words else []


def _alone(parts: dict[str, dict], group: dict) -> list[str]:
    def of(what: str) -> int:
        return sum(one[what] for one in parts.values())

    lines = []
    for whose, contracts, minutes in (
        ("Dhan", "alone_ours", "only_ours"),
        ("FYERS", "alone_theirs", "only_theirs"),
    ):
        found = [one[contracts] for one in parts.values()]
        count, names = sum(o["count"] for o in found), [n for o in found for n in o["names"]]
        quiet = of(f"{minutes}_quiet")
        words = []
        if count:
            traded = f", {of('lacking_minutes'):,} minutes of trade" if whose == "FYERS" else ""
            words.append(f"{_many(count, 'instrument')} ({some(names, count)}{traded})")
        if of(minutes) or quiet:
            words.append(f"{_many(of(minutes), 'minute')} with a trade, {quiet:,} without")
        if words:
            lines.append(f"- Only {whose} has {' and '.join(words)}")
    if count := of("not_answered"):
        lines.append(f"- Not asked of Dhan yet: {count:,}")
    if names := group["not_ours"]:
        lines.append(f"- No file from Dhan yet: {len(names):,} ({some(names, len(names))})")
    return lines or ["- No instrument and no minute is on one side alone"]


# --- the rest -------------------------------------------------------------------------------------


def _unfinished(kept: dict) -> str:
    words = []
    for name, group in kept["groups"].items():
        missing = group["unfinished"]
        if missing and group["parts"]:
            count = len(missing)
            words.append(f"{count} of {group['ready'] + count} {name} ({some(missing, count)})")
        elif missing:
            words.append(name)
    if not kept["night"]["with_mcx"]:
        words.append("Commodities, whose day ends near midnight")
    if awaited := kept["expiring"]["awaited"]:
        words.append(f"what expired that day ({some(awaited, len(awaited))})")
    if not words:
        return "FYERS has finished the whole day."
    return f"Not finished at FYERS, so left out: {'; '.join(words)}."


def _known(kept: dict) -> list[str]:
    return [_late(kept), _lasts(kept), _opens(kept), _expiry(kept)]


def _late(kept: dict) -> str:
    """After 15:30 FYERS goes on for shares and some indices. A single index is not worth a
    range of its own."""
    late = {
        name: group["parts"][_PRICE]
        for name, group in kept["groups"].items()
        if group["parts"].get(_PRICE, {}).get("late_theirs")
    }
    if not late:
        return "15:30 to 15:39: nothing from FYERS yet"
    who = "some" if any(one["late_ours"] for one in late.values()) else "none"
    words = [
        f"{name} {percent(one['late_typical'])}"
        + (f", at most {percent(one['late_most'])}" if one["late_contracts"] > 1 else "")
        for name, one in late.items()
    ]
    count = sum(one["late_contracts"] for one in late.values())
    return (
        f"15:30 to 15:39: FYERS has these minutes for {count} shares and indices, Dhan {who} of "
        f"them. They move the day's last price by {'; '.join(words)}"
    )


def _lasts(kept: dict) -> str:
    """Before 15:30. FYERS' last minute often ends before the day's very last trades."""
    parts = [one for group in kept["groups"].values() for one in group["parts"].values()]
    far, fuller = (sum(one[what] for one in parts) for what in ("far_lasts", "fuller_lasts"))
    if not far:
        return "The last price of the day: none is far apart"
    return (
        f"The last price of the day: far apart for {_many(far, 'instrument')}. In {fuller:,} of "
        "them Dhan counted more trades in the last minute"
    )


def _opens(kept: dict) -> str:
    parts = [one for group in kept["groups"].values() for one in group["parts"].values()]
    minutes, other, carried = (
        sum(one[what] for one in parts) for what in ("minutes", "other_open", "carried_open")
    )
    return (
        f"The open: another one in {share(other, minutes)} of the minutes. In "
        f"{share(carried, other)} of these Dhan's is its own last close"
    )


def _expiry(kept: dict) -> str:
    """What the evening of an expiry has to show: did Dhan serve its contracts to the end?"""
    found = kept["expiring"]
    traded, lacking = found["both"] + found["only_ours"], found["only_theirs"]["count"]
    if found["before_lists"]:
        return "Expiry: not known, for the job had no list of that day"
    if not (found["listed"] or traded or lacking):
        return "Expiry: nothing expired that day"
    unserved = found["unserved"]["count"]
    served = (
        f"no answer for the last day of {unserved:,} ({some(found['unserved']['names'], unserved)})"
        if unserved
        else "all answered to their last day"
    )
    words = f"Expiry: {_many(found['listed'], 'contract')} expired, {served}. {traded:,} traded"
    if found["awaited"]:
        return f"{words}; FYERS has not finished these"
    if not lacking:
        return f"{words}, and FYERS has none that Dhan lacks"
    names = some(found["only_theirs"]["names"], lacking)
    return f"{words}; {lacking:,} more only from FYERS ({names})"


def _others(kept: dict) -> list[str]:
    lines = []
    if kept["levels"]:
        names = [f"{plain(name)} {percent(value)}" for name, value in kept["levels"].items()]
        lines.append(f"Far apart all day, a split or a wrong name: {some(names, len(names))}")
    night = kept["night"]
    for title, found in (
        ("Chains and lists of contracts that are not alike", kept["findings"]),
        ("Files that cannot be read", kept["unreadable"]),
        ("Files not written yet, for want of an answer", night["waiting"]),
        ("Files written without someone who did not answer", night["lacking"]),
        ("Indices that Dhan does not list, and their chains", kept["not_listed"]),
        ("Dhan has these, FYERS no file", kept["not_at_fyers"]),
    ):
        if found["count"]:
            shown = "; ".join(found["names"][:_SHOWN])
            lines.append(f"{title}: {found['count']:,} ({shown}{_more(found['count'])})")
    parts = [one for group in kept["groups"].values() for one in group["parts"].values()]
    for why, count in (
        ("Dhan does not list them", sum(one["not_listed"]["count"] for one in parts)),
        ("they expired before the job had a list", sum(one["too_old"] for one in parts)),
    ):
        if count:
            lines.append(f"Only at FYERS because {why}: {_many(count, 'contract')}")
    return lines


# --- small words --------------------------------------------------------------------------


def share(count: int, of: int) -> str:
    """Rounded down, so that 100% means every single one."""
    if not of:
        return "-"
    return "100%" if count == of else f"{1_000 * count // of / 10:.1f}%"


def has_volume(name: str, part: str) -> bool:
    """An index is not traded: what the sources call its volume is not one."""
    return part != _PRICE or name in _SHARES


def volume_share(ours: int, theirs: int) -> str:
    return f"{100 * ours / theirs:.2f}%"


def rupees(paise: float) -> str:
    return f"₹{paise / 100:,.2f}"


def percent(value: float) -> str:
    """Two figures that mean something: 0.0091%, 0.28%, 3.8%, 41%."""
    if value == 0:
        return "0%"
    decimals = next((n for n, least in ((0, 10), (1, 1), (2, 0.1), (3, 0.01)) if value >= least), 4)
    return f"{value:.{decimals}f}%"


def plain(symbol: str) -> str:
    """Without its exchange: ``NIFTY26DEC26700PE``."""
    return symbol.split(":", 1)[-1]


def some(names: Sequence[str], count: int) -> str:
    return ", ".join(plain(name) for name in names[:_SHOWN]) + _more(count)


def _many(count: int, what: str) -> str:
    return f"{count:,} {what}{'' if count == 1 else 's'}"


def _more(count: int) -> str:
    return f" and {count - _SHOWN:,} more" if count > _SHOWN else ""


def _where(gap: dict) -> str:
    return f"{plain(gap['symbol'])} at {ist_time(gap['stamp']):%H:%M}"


def _long(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B %Y}"


def _moment(when: datetime) -> str:
    return f"{when:%A} {when.day} {when:%B, %H:%M}"
