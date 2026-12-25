"""The comparison beside the job: started in time, ended in time, never the job's trouble."""

from __future__ import annotations

import subprocess
import sys
import threading
from datetime import date
from itertools import pairwise

import pytest
from dhan_world import Clock, at

from app.candles_dhan.nightly import watch as module
from app.candles_dhan.nightly.watch import Watch
from app.candles_dhan.sessions import Sessions

FRI, MON, TUE = date(2026, 12, 25), date(2026, 12, 28), date(2026, 12, 29)


class Look:
    """A process that ends after some seconds of the watch's clock."""

    def __init__(self, clock, seconds=0.0, code=0):
        self.clock, self.ends, self.code = clock, clock.now + seconds, code
        self.is_ended_early = False

    def poll(self):
        return self.code if self.clock.now >= self.ends else None

    def terminate(self):
        self.is_ended_early = True

    def wait(self):
        return -15


class Bench:
    def __init__(self, root, now, *looks, until=None):
        self.clock = Clock(now)
        self.looks = list(looks) or [{}]
        self.started: list[date] = []
        self.made: list[Look] = []
        self.said: list[str] = []
        (root / "_state/dhan/lists").mkdir(parents=True)
        (root / f"_state/dhan/lists/{FRI}.csv.zst").touch()
        self.watch = Watch(
            root,
            root / "side",
            Sessions(frozenset({FRI})),
            until=until,
            start=self._start,
            clock=self.clock,
            say=self.said.append,
        )
        self.watch._stop.wait = self._pass

    def _pass(self, seconds):
        self.clock.sleep(seconds)
        return False

    def _start(self, day):
        self.started.append(day)
        given = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        self.made.append(Look(self.clock, **given))
        return self.made[-1]


def test_a_look_is_started_when_it_is_due(tmp_path):
    bench = Bench(tmp_path, at(MON, "21:59"))
    bench.watch.step()
    assert bench.started == []

    bench.clock.now = at(MON, "22:00")
    bench.watch.step()
    assert bench.started == [MON]


def test_a_look_that_fails_is_tried_three_times_a_quarter_of_an_hour_apart(tmp_path):
    bench = Bench(tmp_path, at(MON, "22:00"), {"code": 1})

    moments = []
    for _ in range(120):  # two hours
        before = len(bench.started)
        bench.watch.step()
        if len(bench.started) > before:
            moments.append(bench.clock.now)
        bench.clock.sleep(60)

    assert bench.started == [MON] * 3
    assert all(late - early >= 15 * 60 for early, late in pairwise(moments))
    assert [line.rsplit("; ", 1)[1] for line in bench.said] == [
        "tried again in a quarter of an hour",
        "tried again in a quarter of an hour",
        "given up until the next",
    ]
    # The next moment is another one: it is tried again then.
    bench.clock.now = at(TUE, "01:00")
    bench.watch.step()
    assert len(bench.started) == 4


def test_a_look_that_hangs_is_ended(tmp_path):
    bench = Bench(tmp_path, at(MON, "22:00"), {"seconds": 1e9})

    bench.watch.step()

    assert bench.made[0].is_ended_early
    assert bench.clock.now - at(MON, "22:00") == pytest.approx(module.MOST_SECONDS, abs=5)


def test_a_look_never_runs_into_the_markets_hours(tmp_path):
    bench = Bench(tmp_path, at(TUE, "08:50"), {"seconds": 3_000})

    bench.watch.step()

    assert bench.made[0].is_ended_early
    assert bench.clock.now < at(TUE, "09:00")


def test_the_end_of_the_job_ends_the_look(tmp_path):
    bench = Bench(tmp_path, at(MON, "22:00"), {"seconds": 1e9})
    bench.watch._stop.set()

    bench.watch.step()

    assert bench.made[0].is_ended_early
    assert bench.said == []  # nobody is told of a failure that is none


def test_a_day_of_the_jobs_own_is_not_compared(tmp_path):
    bench = Bench(tmp_path, at(MON, "22:00"), until=MON)

    bench.watch.step()

    assert bench.started == []


def test_a_fault_in_the_watch_stays_in_the_watch(tmp_path, monkeypatch):
    bench = Bench(tmp_path, at(MON, "22:00"))
    seen = threading.Event()

    def fail(*_, **__):
        seen.set()
        raise OSError("no such folder")

    monkeypatch.setattr(module, "due", fail)
    del bench.watch._stop.wait  # the real one, so that the thread sleeps
    bench.watch.begin()

    assert seen.wait(5)
    assert bench.watch._thread.is_alive()
    bench.watch.end()
    assert not bench.watch._thread.is_alive()


def test_the_look_is_the_jobs_own_command(monkeypatch):
    made = []
    monkeypatch.setattr(subprocess, "Popen", lambda command, **given: made.append(command))

    module._start(MON)

    assert made == [[sys.executable, "-m", "app.candles_dhan", "nightly", "--day", "2026-12-28"]]


def test_a_look_gives_way_to_everything_else(monkeypatch, tmp_path):
    given = []
    monkeypatch.setattr(module.os, "nice", given.append)
    monkeypatch.setattr(module, "_OOM_SCORE", tmp_path / "score")

    module.step_back()

    assert given == [15]
    assert (tmp_path / "score").read_text() == "1000"

    monkeypatch.setattr(module, "_OOM_SCORE", tmp_path / "none" / "score")
    module.step_back()  # not every system lets it
