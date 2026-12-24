"""The pace: never faster than Dhan allows, never more than the day's share."""

from __future__ import annotations

from datetime import date

import pytest
from dhan_world import at

from app.candles_dhan.pace import DayIsFull, Pace

MON, TUE = date(2026, 12, 28), date(2026, 12, 29)


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _pace(clock, *, asked=0, per_day=80_000) -> Pace:
    return Pace({MON: asked}, per_day=per_day, clock=clock, sleep=clock.sleep)


def _taken(pace, clock, count) -> list[float]:
    found = []
    for _ in range(count):
        pace.take()
        found.append(clock.now)
    return found


def test_requests_start_apart_and_stay_under_ten_thousand_an_hour():
    clock = Clock(at(MON, "16:00"))
    times = _taken(_pace(clock), clock, 100)

    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert min(gaps) == pytest.approx(1 / 2.7)
    assert 3_600 / min(gaps) < 10_000


def test_a_pause_is_not_made_up_for_with_a_burst():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()
    clock.now += 600

    times = _taken(pace, clock, 3)

    assert times[2] - times[0] == pytest.approx(2 / 2.7)


def test_each_refusal_for_pace_waits_a_minute_and_slows_what_follows():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()
    before = clock.now

    assert pace.slow_down() == 1
    times = _taken(pace, clock, 2)

    assert times[0] - before == pytest.approx(60)
    assert times[1] - times[0] == pytest.approx(1.5 / 2.7)


def test_refusals_that_come_together_count_once():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()

    assert [pace.slow_down() for _ in range(4)] == [1, 1, 1, 1]
    pace.take()
    assert pace.slow_down() == 2


def test_a_new_day_starts_at_the_full_pace_again():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    for _ in range(4):
        pace.take()
        pace.slow_down()
    assert pace.slow_down() == 4

    clock.now = at(TUE, "16:00")
    times = _taken(pace, clock, 2)

    assert times[1] - times[0] == pytest.approx(1 / 2.7)
    assert pace.slow_down() == 1


def test_the_day_ends_at_its_share_what_an_earlier_run_asked_included():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock, asked=79_998)

    pace.take()
    pace.take()
    with pytest.raises(DayIsFull):
        pace.take()


def test_midnight_starts_a_new_share():
    clock = Clock(at(MON, "23:59"))
    pace = _pace(clock, asked=80_000)
    with pytest.raises(DayIsFull):
        pace.take()

    clock.now = at(TUE, "00:00")

    pace.take()


def test_a_warning_right_after_a_refusal_still_slows_as_much_as_a_warning():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()

    assert (pace.slow_down(), pace.slow_down(by=4.0)) == (1, 1)
    pace.slow_down()  # another worker's plain refusal of the same moment
    times = _taken(pace, clock, 2)

    assert times[1] - times[0] == pytest.approx(4 / 2.7)


def test_the_pace_after_a_warning_does_not_recover_at_midnight():
    clock = Clock(at(MON, "23:30"))
    pace = _pace(clock)
    pace.take()
    pace.slow_down(by=4.0)

    clock.now = at(TUE, "00:30")
    times = _taken(pace, clock, 2)
    assert times[1] - times[0] == pytest.approx(4 / 2.7)

    clock.now = at(date(2026, 12, 30), "16:00")
    times = _taken(pace, clock, 2)
    assert times[1] - times[0] == pytest.approx(1 / 2.7)
