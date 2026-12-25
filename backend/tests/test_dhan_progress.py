"""What the job says of itself while it works, for the dashboard."""

from __future__ import annotations

import json

import pytest
from dhan_world import at
from test_dhan_cli import MON, Bench, _apart, account  # noqa: F401 - fixtures
from test_dhan_run import EVENING, TUE
from test_dhan_run import Bench as RunBench

from app.api.candles import Progress as Known
from app.candles_dhan import progress as module
from app.candles_dhan.client import Reply
from app.candles_dhan.due import done_already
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

    # The first word is said before anything else is done.
    first = seen.pop(0)
    assert (first["state"], first["why"]) == ("waiting", "it is starting")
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


@pytest.mark.usefixtures("account")
def test_the_week_is_there_from_the_first_picture_that_can_have_it(tmp_path, monkeypatch, seen):
    """In the market's hours one picture is written, and then nothing for hours."""
    monkeypatch.setenv("DHAN_PROGRESS_FILE", str(tmp_path / "progress.json"))
    for now in (at(MON, "16:05"), at(TUE, "10:00")):
        bench = Bench(now)
        rounds = iter([False, True])
        bench.tools.stopping = lambda rounds=rounds: next(rounds)
        seen.clear()
        assert bench.run("serve") == 0

    [starting, quiet, *_] = seen
    assert (starting["state"], quiet["state"]) == ("waiting", "quiet")
    assert starting["week"] is None and quiet["week"]["held"] > 0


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


# --- a restart in the middle of an evening ------------------------------------------------------


def _steps(progress) -> dict[str, tuple[int, int, int]]:
    progress.write()
    picture = json.loads(progress._path.read_text())
    return {s["step"]: (s["done"], s["of"], s["with_candles"]) for s in picture["steps"]}


def _stopped_after(bench, count):
    """The container is stopped once so many questions were answered."""
    asked = len(bench.dhan.asked)

    def stop(ask, token):
        if len(bench.dhan.asked) - asked > count:
            bench.run.stop()

    bench.dhan.before = stop
    return bench.run.once()


def _restarted(bench, tmp_path):
    """The same store, and nothing left of what the job had in its head."""
    before, bench.dhan.before = bench.run, lambda ask, token: None
    bench.run = bench.new_run()
    bench.run.progress = Progress(tmp_path / "progress.json", clock=bench.clock)
    assert bench.run.progress is not before.progress
    return bench.run


def test_after_a_restart_the_evening_goes_on_from_where_it_was(tmp_path):
    whole = _run(tmp_path / "whole")
    whole.run.progress._path = tmp_path / "whole.json"
    whole.run.once()
    at_once = _steps(whole.run.progress)
    whole.store.close()

    bench = _run(tmp_path / "cut")
    bench.run.progress._path = tmp_path / "progress.json"
    assert "asked to stop" in _stopped_after(bench, 7).stopped
    held = sum(one.to is not None for one in bench.store.held_all().values())
    assert held >= 7

    run, first = _restarted(bench, tmp_path), []
    plan = run.progress.plan

    def note(*given):
        plan(*given)
        first.append(_steps(run.progress))

    run.progress.plan = note
    run.once()
    bench.store.close()

    # What was held before the restart is counted at once, and the sums are those of a whole run.
    assert sum(done for done, _, _ in first[0].values()) >= held
    assert {name: of for name, (_, of, _) in first[0].items()}.items() <= {
        name: of for name, (_, of, _) in at_once.items()
    }.items()
    assert _steps(run.progress) == at_once


def test_a_restart_after_everything_was_asked_shows_it_as_done(tmp_path):
    bench = _run(tmp_path)
    bench.run.once()
    before = _steps(bench.run.progress)

    run = _restarted(bench, tmp_path)
    run.once()
    bench.store.close()

    after = _steps(run.progress)
    for step in ("index spots", "expiring today", "futures", "cash stocks"):
        assert after[step] == before[step] and before[step][0] > 0
    assert all(done == of for done, of, _ in after.values())
    assert sum(done for done, _, _ in after.values()) > 5


def test_what_failed_is_not_counted_as_done_by_a_restart(tmp_path):
    bench = _run(tmp_path)
    bench.dhan.before = lambda ask, token: (
        Reply("not what was asked for") if ask.instrument.security_id == 2885 else None
    )
    bench.run.once()

    run, first = _restarted(bench, tmp_path), []
    plan = run.progress.plan
    run.progress.plan = lambda *given: (plan(*given), first.append(_steps(run.progress)))
    run.once()
    bench.store.close()

    assert first[0]["cash stocks"] == (0, 1, 0)


def test_mcx_of_the_day_before_is_not_counted_for_this_evening(tmp_path):
    """At 16:00 MCX's last closed day is Monday's. Tuesday's is asked near midnight."""
    bench = _run(tmp_path)
    bench.run.once()
    assert bench.held("MCX_COMM", 300) == MON

    run = _restarted(bench, tmp_path)
    run.once()
    assert "MCX" not in _steps(run.progress)

    bench.clock.now = at(TUE, "23:57")
    run.once()
    bench.store.close()
    assert _steps(run.progress)["MCX"] == (1, 1, 1)


def test_what_a_small_trial_leaves_out_is_not_counted_either(tmp_path):
    bench = _run(tmp_path)
    bench.run.once()

    def without_shares(work):
        return None if work.phase is Phase.CASH else work

    now = bench.run._now()
    everything = done_already(bench.store, bench.sessions, now)
    narrowed = done_already(bench.store, bench.sessions, now, without_shares)
    bench.store.close()

    assert everything.pop(Phase.CASH) == (1, 1)
    assert narrowed == everything


def test_a_count_that_fails_costs_the_count_alone(tmp_path, monkeypatch, caplog):
    def fails(*_, **__):
        raise RuntimeError("no such table")

    monkeypatch.setattr("app.candles_dhan.run.done_already", fails)
    bench = _run(tmp_path)

    report = bench.run.once()
    bench.store.close()

    assert report.stopped is None and report.asked > 5
    assert _steps(bench.run.progress)["cash stocks"] == (1, 1, 1)
