"""What the job says of itself while it works, for the dashboard."""

from __future__ import annotations

import json

import pytest
from dhan_world import at
from test_dhan_cli import MON, Bench, _apart, account  # noqa: F401 - fixtures
from test_dhan_run import EVENING
from test_dhan_run import Bench as RunBench

from app.api.candles import Progress as Known
from app.candles_dhan import progress as module
from app.candles_dhan.order import Phase
from app.candles_dhan.progress import Progress, State
from app.candles_dhan.week import Week


@pytest.fixture
def seen(tmp_path, monkeypatch):
    """Every picture the job writes."""
    pictures = []
    replace = module.os.replace

    def keep(partial, path):
        if path.name in ("progress.json", "p.json"):
            pictures.append(json.loads(partial.read_text()))
        replace(partial, path)

    monkeypatch.setattr(module.os, "replace", keep)
    return pictures


def _run(tmp_path, **changes) -> RunBench:
    bench = RunBench(tmp_path / "job", **changes)
    bench.run.progress._path = tmp_path / "progress.json"
    bench.run.progress._clock = bench.clock
    return bench


def test_an_evening_is_told_step_by_step(tmp_path, seen, monkeypatch):
    monkeypatch.setattr(module, "EVERY_SECONDS", 0)
    bench = _run(tmp_path)

    report = bench.run.once()
    bench.store.close()

    for picture in seen:
        Known.model_validate(picture)  # the backend understands each of them
    titles = [p["current"]["title"] for p in seen if p["current"]]
    assert "NSE NIFTY 2026-12-29" in titles
    last = {step["step"]: step for step in seen[-1]["steps"]}
    asked = {phase.value: counts["asked"] for phase, counts in report.phases.items()}
    assert {name: step["done"] for name, step in last.items()} == asked
    assert all(step["done"] == step["of"] for step in last.values())
    assert seen[-1]["requests"]["today"] == report.asked
    assert seen[-1]["recent"][0]["done"] > 0
    order = [phase.value for phase in Phase]
    assert [s["step"] for s in seen[-1]["steps"]] == sorted(last, key=order.index)


def test_the_plan_is_known_before_the_first_answer(tmp_path, seen, monkeypatch):
    monkeypatch.setattr(module, "EVERY_SECONDS", 0)
    bench = _run(tmp_path)
    bench.run.once()
    bench.store.close()

    first = next(p for p in seen if p["current"])

    assert sum(step["of"] for step in first["steps"]) > sum(s["done"] for s in first["steps"])


def test_a_second_run_of_the_evening_goes_on_counting(tmp_path):
    progress = Progress(tmp_path / "p.json", clock=lambda: EVENING)
    from app.candles_dhan.order import Work

    def work(count):
        return Work(Phase.CASH, "NSE", tuple(range(count)), MON)

    progress.evening(MON, MON)
    progress.plan([work(10)])
    for _ in range(4):
        progress.count(Phase.CASH, has_candles=True)
    progress.evening(MON, MON)
    progress.plan([work(6)])
    progress.write()

    [step] = json.loads((tmp_path / "p.json").read_text())["steps"]
    assert (step["done"], step["of"], step["with_candles"]) == (4, 10, 4)

    progress.evening(MON.replace(day=29), MON)
    progress.plan([work(3)])
    progress.write()
    [step] = json.loads((tmp_path / "p.json").read_text())["steps"]
    assert (step["done"], step["of"]) == (0, 3)


def test_it_writes_every_few_seconds_and_not_for_every_answer(tmp_path, seen):
    now = [EVENING]
    progress = Progress(tmp_path / "p.json", clock=lambda: now[0])
    progress.state(State.ASKING)
    for _ in range(100):
        now[0] += 0.4
        progress.count(Phase.CASH, has_candles=True)

    assert 6 <= len(seen) <= 9  # forty seconds, one in five


def test_a_folder_that_is_gone_costs_nothing_but_the_picture(tmp_path):
    bench = _run(tmp_path)
    bench.run.progress._path = tmp_path / "gone" / "progress.json"

    report = bench.run.once()
    bench.store.close()

    assert report.stopped is None


def test_a_week_that_cannot_be_counted_leaves_the_rest(tmp_path):
    progress = Progress(tmp_path / "p.json", clock=lambda: EVENING)

    def fails():
        raise RuntimeError("the store is busy")

    progress.week = fails
    progress.state(State.ASKING)

    assert json.loads((tmp_path / "p.json").read_text())["week"] is None


@pytest.mark.usefixtures("account")
def test_the_service_says_what_it_waits_for_and_that_it_stopped(tmp_path, monkeypatch, seen):
    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress.json"))
    monkeypatch.setenv("DHAN_CANDLES_FROM", str(MON))
    bench = Bench(at(MON, "10:00"))
    rounds = iter([False, False, True])
    bench.tools.stopping = lambda: next(rounds)

    assert bench.run("serve") == 0

    states = [picture["state"] for picture in seen]
    assert states[0] == "quiet"
    assert seen[0]["until_ms"] == at(MON, "16:00") * 1_000
    assert "asking" in states and "writing" in states
    assert states[-2:] == ["waiting", "stopped"]
    waiting = seen[-2]
    assert waiting["until_ms"] > waiting["written_at_ms"]
    assert waiting["week"]["held"] > 0
    assert waiting["writes_from"] == str(MON)
    text = json.dumps(seen)
    assert "cf-secret" not in text and "1100000001" not in text


def test_without_an_account_it_says_that(tmp_path, monkeypatch, seen):
    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress.json"))
    bench = Bench(at(MON, "16:05"))
    bench.tools.stopping = lambda: True

    bench.run("serve")

    assert [picture["state"] for picture in seen] == ["no_account"]


def test_a_long_word_is_cut_and_the_backend_still_understands(tmp_path):
    progress = Progress(tmp_path / "p.json", clock=lambda: EVENING)
    progress.troubles = lambda: {"notes": ["x" * 5_000]}
    progress.state(State.WAITING, "y" * 5_000, until=EVENING)

    picture = json.loads((tmp_path / "p.json").read_text())

    Known.model_validate(picture)
    assert len(picture["why"]) == len(picture["troubles"][0]["names"][0]) == module.MOST_LETTERS


def test_what_was_lost_before_is_told_from_the_start_of_a_run(tmp_path, seen, monkeypatch):
    monkeypatch.setattr(module, "EVERY_SECONDS", 0)
    bench = _run(tmp_path)
    bench.store.note_lost("NSE NIFTY 2026-12-22", MON, "no last day for 57 contracts")
    bench.run.once()
    bench.store.close()

    assert seen[0]["troubles"][0]["names"] == ["NSE NIFTY 2026-12-22: no last day for 57 contracts"]


def test_a_store_without_a_list_has_no_week(tmp_path):
    progress = Progress(tmp_path / "p.json", clock=lambda: EVENING)
    progress.week = lambda: Week(MON, MON, MON, due=0, held=0)
    progress.state(State.WAITING)

    assert json.loads((tmp_path / "p.json").read_text())["week"] is None
