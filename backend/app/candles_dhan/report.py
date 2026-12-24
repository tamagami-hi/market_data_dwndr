"""A run's report in words, and kept as JSON for the status command."""

from __future__ import annotations

from app.candles_dhan.ist import ist_time
from app.candles_dhan.run import Report
from app.candles_dhan.week import Week, text_of
from app.candles_dhan.week import as_json as week_json

_MOST_NAMES = 8


def as_json(report: Report, waiting: list[str], week: Week | None = None) -> dict:
    return {
        "session": str(report.session),
        "mcx_day": str(report.mcx_day),
        "began": ist_time(report.began).isoformat(timespec="seconds"),
        "ended": ist_time(report.ended).isoformat(timespec="seconds"),
        "asked": report.asked,
        "phases": {
            phase.value: {what: counts[what] for what in ("asked", "with candles")}
            for phase, counts in report.phases.items()
        },
        "unserved": report.unserved,
        "failed": report.failed,
        "silent": report.silent,
        "lacking": report.lacking,
        "lost": report.lost,
        "odd": dict(report.odd),
        "notes": report.notes,
        "waiting": waiting,
        "stopped": report.stopped,
        "resume_at": ist_time(report.resume_at).isoformat() if report.resume_at else None,
        "week": week_json(week) if week else None,
    }


def as_text(kept: dict) -> str:
    """``kept`` is what ``as_json`` gave. Short: it is read on a phone."""
    lines = [
        f"Dhan candles for {kept['session']}: {kept['asked']:,} requests, "
        f"{kept['began'][11:16]} to {kept['ended'][11:16]}."
    ]
    if kept["stopped"]:
        when = f", goes on at {kept['resume_at'][11:16]}" if kept["resume_at"] else ""
        lines.append(f"Stopped: {kept['stopped']}{when}.")
    lines += [
        f"  {phase}: {counts['asked']:,} answered, {counts['with candles']:,} with candles"
        for phase, counts in kept["phases"].items()
    ]
    for title, names in (
        ("Not served on its last evening", kept["unserved"]),
        ("LOST", kept["lost"]),
        ("Expired without a candle on their last day, asked for again", kept["silent"]),
        ("Failed", kept["failed"]),
        ("Written without someone who did not answer", kept["lacking"]),
        ("Waiting for an answer", kept["waiting"]),
    ):
        if names:
            more = f" and {len(names) - _MOST_NAMES} more" if len(names) > _MOST_NAMES else ""
            lines.append(f"{title}: {'; '.join(names[:_MOST_NAMES])}{more}")
    if kept["odd"]:
        lines.append(f"Odd candles left out: {kept['odd']}")
    lines += [f"Note: {note}" for note in kept["notes"]]
    if kept.get("week"):
        lines.append(text_of(kept["week"]))
    return "\n".join(lines)
