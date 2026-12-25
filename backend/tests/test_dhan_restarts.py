"""An end the job did not choose is told at its next start; one it was asked for is not."""

from __future__ import annotations

import json
import os
import signal

import pytest
from dhan_world import Clock, at
from test_dhan_cli import MON, Bench, _apart, account  # noqa: F401 - fixtures

from app.api.candles import Progress as Known
from app.candles_dhan import cli
from app.candles_dhan.ist import DAY
from app.candles_dhan.progress import Progress, State
from app.candles_dhan.restarts import MOST_KEPT, note_asked, restarts_at_start, words

SIX = at(MON, "18:02")
ASKING = {
    "state": "asking",
    "written_at_ms": (SIX - 3) * 1_000,
    "session": "2026-12-28",
    "current": {"step": "cash stocks", "title": "cash"},
}


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "progress" / "progress.json"
    path.parent.mkdir()
    return path


def _left(picture, **given) -> None:
    picture.write_text(json.dumps({**ASKING, **given}))


def _told(picture, now=SIX) -> list[str]:
    return [words(one) for one in restarts_at_start(picture, now)]


def test_a_job_that_ended_in_the_middle_is_told_with_what_it_did(picture):
    _left(picture)

    assert _told(picture) == ["28 Dec, 18:02, while it asked for cash stocks"]


@pytest.mark.parametrize(
    ("given", "told"),
    [
        ({"current": None}, "28 Dec, 18:02, while it asked Dhan"),
        ({"state": "waiting", "session": None}, "28 Dec, 18:02, while it was starting"),
        ({"state": "quiet", "session": None}, "28 Dec, 18:02, while it waited"),
        ({"state": "writing"}, "28 Dec, 18:02, while it wrote files"),
        ({"state": "waiting", "current": None}, "28 Dec, 18:02, while it waited"),
        ({"state": "quiet", "current": None}, "28 Dec, 18:02, while it waited"),
        (
            {"written_at_ms": at(MON, "17:20") * 1_000},
            "28 Dec, 18:02, while it asked for cash stocks. Before that it last reported on "
            "28 Dec, 17:20",
        ),
        # Waiting it says nothing for hours, so its silence tells nothing.
        (
            {"state": "quiet", "current": None, "written_at_ms": at(MON, "09:00") * 1_000},
            "28 Dec, 18:02, while it waited",
        ),
    ],
)
def test_what_it_did_is_told_in_plain_words(picture, given, told):
    _left(picture, **given)

    assert _told(picture) == [told]


@pytest.mark.parametrize("state", ["stopped", "no_account"])
def test_an_end_that_was_said_is_no_restart_by_itself(picture, state):
    _left(picture, state=state, current=None)

    assert _told(picture) == []


def test_an_end_that_was_asked_for_is_none_either_and_counts_once(picture):
    _left(picture)
    note_asked(picture)

    assert _told(picture) == []
    # The mark is used up: if nothing asks for the next end, it is told.
    assert len(_told(picture)) == 1


def test_earlier_ones_are_carried_on_for_three_days_newest_first(picture):
    day = DAY.total_seconds() * 1_000
    _left(
        picture,
        restarts=[
            {"at_ms": SIX * 1_000 - 480_000, "doing": "asked for cash stocks", "reported_ms": None},
            {"at_ms": SIX * 1_000 - 2 * day, "doing": "waited", "reported_ms": None},
            {"at_ms": SIX * 1_000 - 4 * day, "doing": "waited", "reported_ms": None},
        ],
    )

    told = _told(picture)

    assert [one[:13] for one in told] == ["28 Dec, 18:02", "28 Dec, 17:54", "26 Dec, 18:02"]


def test_a_job_that_starts_over_and_over_does_not_fill_the_page(picture):
    many = [{"at_ms": SIX * 1_000 - n, "doing": "waited", "reported_ms": None} for n in range(99)]
    _left(picture, restarts=many)

    assert len(_told(picture)) == MOST_KEPT


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[1]",
        '{"state": 5}',
        '{"state": "asking"}',
        '{"state": "asking", "written_at_ms": "x"}',
        '{"state": "asking", "written_at_ms": 1, "current": "x", "restarts": 7}',
        '{"state": "stopped", "restarts": [{"at_ms": null}, 5]}',
    ],
)
def test_a_picture_that_makes_no_sense_never_stops_the_job(picture, text):
    picture.write_text(text)

    assert all(isinstance(one, str) for one in _told(picture))


def test_without_a_picture_there_is_nothing_to_tell(picture):
    assert _told(picture) == []
    assert restarts_at_start(None, SIX) == ()
    note_asked(None)
    note_asked(picture.parent / "not there" / "progress.json")


def test_a_job_that_runs_on_for_weeks_stops_telling_after_three_days(picture):
    _left(picture)
    clock = Clock(SIX)
    progress = Progress(picture, clock=clock)
    progress.restarts = restarts_at_start(picture, SIX)

    def told() -> list[str]:
        progress.state(State.WAITING)
        return _restarts(json.loads(picture.read_text()))

    assert len(told()) == 1
    clock.now += 3 * 86_400
    assert len(told()) == 1
    clock.now += 60
    assert told() == []


# --- the service itself --------------------------------------------------------------------------


class Killed(BaseException):
    """As when the system ends the process: nothing of the job's own runs any more."""


def _serve(tmp_path, monkeypatch, before=None, now="16:05") -> tuple[dict, Bench]:
    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress" / "progress.json"))
    bench = Bench(at(MON, now))
    rounds = iter([False, True])
    bench.tools.stopping = lambda: next(rounds)
    if before is not None:
        bench.dhan.before = before
        with pytest.raises(Killed):
            bench.run("serve")
    else:
        assert bench.run("serve") == 0
    return json.loads((tmp_path / "progress" / "progress.json").read_text()), bench


def _restarts(found: dict) -> list[str]:
    Known.model_validate(found)  # the backend understands it
    return [name for one in found["troubles"] if one["kind"] == "restarts" for name in one["names"]]


@pytest.mark.usefixtures("account", "picture")
def test_the_service_tells_of_an_end_in_the_middle(tmp_path, monkeypatch):
    def die(ask, token):
        raise Killed

    first, _ = _serve(tmp_path, monkeypatch, die)
    assert first["state"] == "asking" and _restarts(first) == []

    second, bench = _serve(tmp_path, monkeypatch, now="16:09")
    assert len(_restarts(second)) == 1
    assert _restarts(second)[0].startswith("28 Dec, 16:09, while it asked")
    assert "started again by itself: 28 Dec, 16:09" in bench.text

    # The second one ended in order, so the third has nothing new to tell.
    third, bench = _serve(tmp_path, monkeypatch, now="16:20")
    assert _restarts(third) == _restarts(second)
    assert "by itself" not in bench.text


@pytest.mark.usefixtures("account", "picture")
def test_an_end_right_after_an_ordered_stop_is_told_as_well(tmp_path, monkeypatch):
    """The last picture says "stopped" until the job writes a new one: so it does that first."""
    stopped, _ = _serve(tmp_path, monkeypatch)
    assert stopped["state"] == "stopped"

    def dies(*_, **__):
        raise Killed

    with monkeypatch.context() as patched:
        patched.setattr("app.candles_dhan.cli._builder", dies)
        with pytest.raises(Killed):
            Bench(at(MON, "16:09")).run("serve")

    found, _ = _serve(tmp_path, monkeypatch, now="16:10")

    assert _restarts(found) == ["28 Dec, 16:10, while it was starting"]


@pytest.mark.usefixtures("account", "picture")
def test_a_stop_in_the_first_second_is_heard_and_not_told(tmp_path, monkeypatch):
    real = cli._builder

    def stopped_meanwhile(*given, **more):
        os.kill(os.getpid(), signal.SIGTERM)
        return real(*given, **more)

    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress" / "progress.json"))
    before = signal.getsignal(signal.SIGTERM)
    with monkeypatch.context() as patched:
        patched.setattr("app.candles_dhan.cli._builder", stopped_meanwhile)
        bench = Bench(at(MON, "16:09"))
        assert bench.run("serve") == 0
    assert bench.dhan.asked == []
    assert signal.getsignal(signal.SIGTERM) is before

    found, _ = _serve(tmp_path, monkeypatch, now="16:10")

    assert _restarts(found) == []


@pytest.mark.usefixtures("account", "picture")
def test_a_stop_that_was_asked_for_and_took_too_long_is_not_told(tmp_path, monkeypatch):
    """Docker asks, and ends the job half a minute later if it is still writing files."""

    def asked_and_then_killed(ask, token):
        os.kill(os.getpid(), signal.SIGTERM)
        raise Killed

    _serve(tmp_path, monkeypatch, asked_and_then_killed)

    found, _ = _serve(tmp_path, monkeypatch, now="16:09")

    assert _restarts(found) == []
