"""The pace: never faster than Dhan allows, never more than the day's share."""

from __future__ import annotations

from collections import deque
from datetime import date

import pytest
from dhan_world import at

from app.candles_dhan.ist import OFFSET_SECONDS
from app.candles_dhan.pace import MOST_PACE_REFUSALS, DayIsFull, Pace

MON, TUE = date(2026, 12, 28), date(2026, 12, 29)
HOUR = 3_600
# At 2.7 a second Dhan refused after so many, on 25 December 2026.
ALLOWED_IN_AN_HOUR = 9_340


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


def test_requests_start_apart_and_stay_under_what_dhan_allowed_in_an_hour():
    clock = Clock(at(MON, "16:00"))
    times = _taken(_pace(clock), clock, 100)

    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert min(gaps) == pytest.approx(1 / 2.5)
    assert 3_600 / min(gaps) <= 9_000 < ALLOWED_IN_AN_HOUR


def test_a_pause_is_not_made_up_for_with_a_burst():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()
    clock.now += 600

    times = _taken(pace, clock, 3)

    assert times[2] - times[0] == pytest.approx(2 / 2.5)


def test_each_refusal_for_pace_waits_a_minute_and_slows_what_follows():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    pace.take()
    before = clock.now

    assert pace.slow_down() == 1
    times = _taken(pace, clock, 2)

    assert times[0] - before == pytest.approx(60)
    assert times[1] - times[0] == pytest.approx(1.5 / 2.5)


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

    assert times[1] - times[0] == pytest.approx(1 / 2.5)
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

    assert times[1] - times[0] == pytest.approx(4 / 2.5)


def test_the_pace_after_a_warning_does_not_recover_at_midnight():
    clock = Clock(at(MON, "23:30"))
    pace = _pace(clock)
    pace.take()
    pace.slow_down(by=4.0)

    clock.now = at(TUE, "00:30")
    times = _taken(pace, clock, 2)
    assert times[1] - times[0] == pytest.approx(4 / 2.5)

    clock.now = at(date(2026, 12, 30), "16:00")
    times = _taken(pace, clock, 2)
    assert times[1] - times[0] == pytest.approx(1 / 2.5)


def _evening(limit: int, hours: int) -> tuple[int, int]:
    """Against a limit for any 60 minutes: how many were answered, how often it refused."""
    clock = Clock(at(MON, "16:00"))
    pace, ends = _pace(clock), clock.now + 3_600 * hours
    last_hour: deque[float] = deque()
    answered = refused = 0
    while clock.now < ends:
        pace.take()
        while last_hour and last_hour[0] <= clock.now - 3_600:
            last_hour.popleft()
        if len(last_hour) >= limit:
            refused = pace.slow_down()
            if refused >= MOST_PACE_REFUSALS:  # the asker then waits for the next full hour
                clock.now += 3_600 - (clock.now + OFFSET_SECONDS) % 3_600 + 60
        else:
            last_hour.append(clock.now)
            answered += 1
    return answered, refused


def test_an_evening_at_the_limit_dhan_showed_is_never_refused():
    """A monthly expiry needs about 55,000 before the MCX day begins at 23:56."""
    answered, refused = _evening(ALLOWED_IN_AN_HOUR, hours=7)

    assert refused == 0
    assert answered > 55_000


def test_the_refusals_of_one_hour_slow_it_once():
    """The hour stays full for some minutes: on 25 December three refusals in three minutes
    left less than a third of the pace for the rest of the day."""
    answered, refused = _evening(ALLOWED_IN_AN_HOUR - 2_000, hours=7)

    assert refused <= MOST_PACE_REFUSALS
    assert answered > 40_000


def _gap(pace, clock) -> float:
    first, second = _taken(pace, clock, 2)
    return second - first


def _refused(pace, clock) -> int:
    pace.take()
    return pace.slow_down()


def test_an_hour_without_a_refusal_brings_the_full_pace_back():
    """One refusal on 26 December 2026, at 01:18, would have slowed the whole day."""
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    _refused(pace, clock)
    at_refusal = clock.now

    clock.now = at_refusal + HOUR - 5
    assert _gap(pace, clock) == pytest.approx(1.5 / 2.5)
    assert pace.per_second == pytest.approx(2.5 / 1.5)

    clock.now = at_refusal + HOUR
    assert _gap(pace, clock) == pytest.approx(1 / 2.5)
    assert (pace.per_second, pace.refusals) == (pytest.approx(2.5), 1)


def test_the_quiet_hour_counts_from_the_last_refusal():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    begin = clock.now
    _refused(pace, clock)
    clock.now = begin + 50 * 60
    _refused(pace, clock)

    clock.now = begin + HOUR + 60
    assert _gap(pace, clock) == pytest.approx(1.5 / 2.5)

    clock.now = begin + 50 * 60 + HOUR + 1
    assert _gap(pace, clock) == pytest.approx(1 / 2.5)


def test_the_speed_told_is_full_again_while_nothing_is_asked():
    """The page tells it through the pause of a trading day as well."""
    clock = Clock(at(MON, "08:50"))
    pace = _pace(clock)
    _refused(pace, clock)
    assert pace.per_second == pytest.approx(2.5 / 1.5)

    clock.now = at(MON, "12:00")

    assert pace.per_second == pytest.approx(2.5)


def test_a_refusal_after_the_full_pace_came_back_slows_it_as_the_first_did():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    _refused(pace, clock)
    clock.now += HOUR + 1

    assert _refused(pace, clock) == 2

    assert _gap(pace, clock) == pytest.approx(1.5 / 2.5)


def test_a_late_refusal_after_a_quiet_hour_does_not_add_to_the_first():
    """A request already under way may be refused before the next one takes its turn."""
    clock = Clock(at(MON, "10:00"))
    pace = _pace(clock)
    _refused(pace, clock)

    clock.now = at(MON, "12:00")
    pace.slow_down()

    assert pace.per_second == pytest.approx(2.5 / 1.5)


def test_the_last_refusal_of_a_moment_begins_the_quiet_hour():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    _refused(pace, clock)
    clock.now += 50
    pace.slow_down()  # another worker's, counted with the first

    clock.now += HOUR - 20
    assert pace.per_second == pytest.approx(2.5 / 1.5)
    clock.now += 20
    assert pace.per_second == pytest.approx(2.5)


def test_a_warning_right_after_midnight_slows_in_full_after_a_refusal_right_before():
    clock = Clock(at(MON, "23:59") + 50)
    pace = _pace(clock)
    _refused(pace, clock)

    clock.now = at(TUE, "00:00")
    pace.take()
    clock.now = at(TUE, "00:00") + 10
    pace.slow_down(by=4.0)

    assert pace.per_second == pytest.approx(2.5 / 4)


def test_from_the_fifth_refusal_of_a_day_it_stays_slower_until_midnight():
    """Then the limit is really lower, and asking up to it again only collects refusals."""
    clock = Clock(at(MON, "02:00"))
    pace = _pace(clock)
    for _ in range(MOST_PACE_REFUSALS - 1):
        _refused(pace, clock)
        clock.now += HOUR + 1
        assert _gap(pace, clock) == pytest.approx(1 / 2.5)
    _refused(pace, clock)

    clock.now += 5 * HOUR
    assert _gap(pace, clock) == pytest.approx(1.5 / 2.5)
    assert pace.per_second == pytest.approx(2.5 / 1.5)

    clock.now = at(TUE, "00:01")
    assert _gap(pace, clock) == pytest.approx(1 / 2.5)
    _refused(pace, clock)
    clock.now += HOUR + 1
    assert _gap(pace, clock) == pytest.approx(1 / 2.5), "a new day counts anew"


def test_a_quiet_hour_does_not_lift_the_pace_after_a_warning():
    """It stays for 12 hours and to the midnight after them."""
    clock = Clock(at(MON, "08:00"))
    pace = _pace(clock)
    pace.take()
    pace.slow_down(by=4.0)

    clock.now = at(MON, "21:00")
    assert _gap(pace, clock) == pytest.approx(4 / 2.5)
    assert pace.per_second == pytest.approx(2.5 / 4)

    clock.now = at(TUE, "00:01")
    assert _gap(pace, clock) == pytest.approx(1 / 2.5)
    _refused(pace, clock)
    clock.now += HOUR + 1
    assert _gap(pace, clock) == pytest.approx(1 / 2.5)


def test_refusals_of_two_hours_without_a_quiet_one_slow_it_each_time():
    clock = Clock(at(MON, "16:00"))
    pace = _pace(clock)
    begin = clock.now
    counted = []
    for minutes in (0, 50, 70):
        clock.now = begin + minutes * 60
        counted.append(_refused(pace, clock))

    assert counted == [1, 2, 3]
    assert _gap(pace, clock) == pytest.approx(1.5 * 1.5 / 2.5)


@pytest.mark.parametrize("limit", [8_900, 8_500, 8_000, 6_100, 4_000])
def test_at_a_lower_limit_an_evening_gets_no_less_than_by_staying_slow(limit, monkeypatch):
    """Coming back up meets such a limit again, and each refusal costs a minute or more."""
    answered, refused = _evening(limit, hours=7)
    monkeypatch.setattr("app.candles_dhan.pace.QUIET_SECONDS", float("inf"))
    answered_slowly, refused_slowly = _evening(limit, hours=7)

    assert answered >= answered_slowly
    assert refused <= max(refused_slowly, MOST_PACE_REFUSALS)


def test_the_hour_of_a_refusal_before_midnight_does_not_split_the_new_days():
    clock = Clock(at(MON, "23:50"))
    pace = _pace(clock)
    _refused(pace, clock)

    for moment in ("00:10", "00:55"):
        clock.now = at(TUE, moment)
        _refused(pace, clock)

    assert pace.per_second == pytest.approx(2.5 / 1.5)


def test_a_refusal_just_before_midnight_does_not_hide_the_first_of_the_new_day():
    clock = Clock(at(MON, "23:50"))
    pace = _pace(clock)
    pace.take()
    pace.slow_down()

    clock.now = at(TUE, "00:10")
    pace.take()
    pace.slow_down()
    times = _taken(pace, clock, 2)

    assert times[1] - times[0] == pytest.approx(1.5 / 2.5)
