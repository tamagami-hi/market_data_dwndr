"""How far two sources are apart: each number against a day small enough to count by hand."""

from __future__ import annotations

import numpy as np
import pytest

from app.candles_dhan.dayfile import CANDLE, FLAG_OI, FLAG_PRESENT, FLAG_VOLUME
from app.candles_dhan.nightly.measure import Far, Measure, measure

KNOWN = FLAG_PRESENT | FLAG_VOLUME | FLAG_OI
START = 1_800_000_000


def _rows(*candles) -> np.ndarray:
    """Candles of (minute, open, high, low, close, volume, open interest)."""
    rows = np.zeros(len(candles), CANDLE)
    for row, (minute, *prices, volume, oi) in zip(rows, candles, strict=True):
        row["stamp"], row["flags"] = START + 60 * minute, KNOWN
        row["open"], row["high"], row["low"], row["close"] = prices
        row["volume"], row["oi"] = volume, oi
    return rows


FLAT = (100, 100, 100, 100, 5, 9)


def test_minutes_are_compared_price_by_price():
    ours = {"A": _rows((0, *FLAT), (1, 100, 110, 100, 105, 5, 9), (2, *FLAT))}
    theirs = {"A": _rows((0, *FLAT), (1, 101, 110, 100, 105, 6, 9), (2, 100, 100, 100, 90, 5, 8))}

    found = measure(ours, theirs)

    assert (found.contracts, found.minutes, found.same_close, found.same_four) == (1, 3, 2, 1)
    assert (found.same_volume, found.with_oi, found.same_oi) == (2, 3, 2)


def test_the_widest_gap_and_the_farthest_in_per_cent_are_two_things():
    ours = {"BIG": _rows((0, *FLAT[:3], 100_100, 1, 0)), "SMALL": _rows((3, *FLAT[:3], 15, 1, 0))}
    theirs = {"BIG": _rows((0, *FLAT[:3], 100_000, 1, 0)), "SMALL": _rows((3, *FLAT[:3], 10, 1, 0))}

    found = measure(ours, theirs)

    assert (found.widest.symbol, found.widest.paise, found.widest.stamp) == ("BIG", 100, START)
    assert found.farthest.symbol == "SMALL"
    assert found.farthest.percent == pytest.approx(50)
    assert found.farthest.stamp == START + 180
    assert found.typical() == (pytest.approx(52.5), pytest.approx((0.1 + 50) / 2))


def test_far_apart_means_both_in_per_cent_and_in_rupees():
    """A tick is much of a cheap option, and five rupees are nothing on an index."""
    theirs = _rows(*((n, *FLAT[:3], close, 1, 0) for n, close in enumerate((100, 100_000, 1_000))))
    ours = theirs.copy()
    ours["close"] += [20, 500, 200]  # 20% but 20 paise; 5 rupees but 0.5%; both

    found = measure({"A": ours}, {"A": theirs}, far=Far(percent=5, paise=100))

    assert found.minutes - found.same_close == 3
    assert found.far_closes == 1
    assert found.far_lasts == 1  # the day's last price is the third
    assert measure({"A": ours}, {"A": theirs}).far_closes == 0


def test_the_days_high_low_and_last_price_are_each_contracts_own():
    ours = {
        "A": _rows((0, 100, 120, 90, 100, 1, 0), (1, 100, 110, 95, 104, 1, 0)),
        "B": _rows((0, 100, 100, 100, 100, 1, 0)),
    }
    theirs = {
        "A": _rows((0, 100, 110, 90, 100, 1, 0), (1, 100, 120, 95, 100, 1, 0)),
        "B": _rows((0, 100, 101, 100, 100, 1, 0)),
    }

    found = measure(ours, theirs)

    assert (found.days, found.same_high, found.same_low, found.same_last) == (2, 1, 2, 1)


def test_a_last_price_far_off_is_told_apart_where_dhan_counted_later_trades():
    def day(close, volume, before=5):
        return _rows((0, *FLAT[:4], before, 0), (1, *FLAT[:3], close, volume, 0))

    ours = {"A": day(200, 9), "B": day(200, 5), "C": day(200, 4, before=99), "D": day(101, 9)}
    theirs = {name: day(100, 5) for name in ours}

    found = measure(ours, theirs, far=Far(percent=5, paise=10))

    assert (found.far_lasts, found.fuller_lasts) == (3, 1)


def test_a_last_minute_that_dhan_lacks_is_not_excused_by_the_volume_of_the_one_before():
    ours = {"A": _rows((0, *FLAT[:4], 500, 0))}
    theirs = {"A": _rows((0, *FLAT[:4], 500, 0), (1, 100, 150, 100, 150, 5, 0))}

    found = measure(ours, theirs, far=Far(percent=5, paise=10))

    assert (found.far_lasts, found.fuller_lasts) == (1, 0)


def test_a_high_or_low_counts_as_far_once_for_each_contract():
    ours = {
        "BOTH": _rows((0, 100, 200, 50, 100, 1, 0)),
        "LOW": _rows((0, 100, 100, 50, 100, 1, 0)),
        "HIGH": _rows((0, 100, 200, 100, 100, 1, 0)),
        "TICK": _rows((0, 100, 101, 99, 100, 1, 0)),
    }
    theirs = {name: _rows((0, *FLAT)) for name in ours}

    found = measure(ours, theirs, far=Far(percent=5, paise=10))

    assert (found.same_high, found.same_low, found.far_highs_lows) == (1, 1, 3)


def test_minutes_of_one_side_are_counted_with_and_without_a_trade():
    ours = {"A": _rows((0, *FLAT), (1, *FLAT), (2, 100, 100, 100, 100, 0, 9))}
    theirs = {"A": _rows((0, *FLAT), (5, 100, 100, 100, 100, 0, 9))}

    found = measure(ours, theirs)

    assert (found.only_ours, found.only_ours_quiet) == (1, 1)
    assert (found.only_theirs, found.only_theirs_quiet) == (0, 1)
    assert (found.volume_ours, found.volume_theirs) == (10, 5)


def test_an_open_that_is_the_last_close_is_recognised():
    ours = {"A": _rows((0, 100, 100, 100, 102, 1, 0), (1, 102, 105, 102, 105, 1, 0))}
    theirs = {"A": _rows((0, 99, 100, 99, 102, 1, 0), (1, 103, 105, 103, 105, 1, 0))}

    found = measure(ours, theirs)

    # The first minute has none before it, so its open is only another one.
    assert (found.other_open, found.carried_open) == (2, 1)


def test_the_close_before_is_never_another_contracts():
    ours = {"A": _rows((0, 100, 100, 100, 102, 1, 0)), "B": _rows((0, 102, 102, 102, 102, 1, 0))}
    theirs = {"A": _rows((0, 100, 100, 100, 102, 1, 0)), "B": _rows((0, 103, 103, 102, 102, 1, 0))}

    assert measure(ours, theirs).carried_open == 0


def test_what_comes_after_the_session_is_counted_apart():
    session = (START, START + 120)
    ours = {"A": _rows((0, *FLAT), (1, *FLAT))}
    theirs = {"A": _rows((0, *FLAT), (1, *FLAT), (2, 100, 103, 100, 103, 10, 9))}

    found = measure(ours, theirs, session)

    assert (found.minutes, found.only_theirs, found.same_high, found.same_last) == (2, 0, 1, 1)
    assert (found.late_ours, found.late_theirs, found.late_contracts) == (0, 1, 1)
    assert (found.late_volume, found.late_day_volume) == (10, 20)
    assert np.concatenate(found.late_percent) == pytest.approx([3])


def test_measures_add_up_to_what_all_at_once_gives():
    a = {"A": _rows((0, *FLAT), (1, 100, 110, 100, 105, 5, 9))}
    b = {"A": _rows((0, *FLAT), (1, 101, 110, 100, 108, 6, 9))}
    c, d = ({name.lower(): rows for name, rows in side.items()} for side in (a, b))

    apart, together = measure(a, b) + measure(c, d), measure(a | c, b | d)

    for name in ("contracts", "minutes", "same_close", "same_four", "days", "volume_ours"):
        assert getattr(apart, name) == getattr(together, name)
    assert apart.typical() == together.typical()
    assert apart.widest.paise == together.widest.paise == 3


@pytest.mark.parametrize("theirs", [{}, {"B": _rows((0, *FLAT))}, {"A": _rows()}])
def test_nothing_in_common_is_no_fault(theirs):
    found = measure({"A": _rows((0, *FLAT))}, theirs, (START, START + 60))

    assert found.minutes == 0
    assert (found + Measure()).typical() == (0, 0)
    assert (found.far_closes, found.widest) == (0, None)


def test_a_price_of_nothing_divides_nothing():
    ours, theirs = _rows((0, *FLAT[:3], 5, 1, 0)), _rows((0, *FLAT[:3], 0, 1, 0))

    found = measure({"A": ours}, {"A": theirs})

    assert found.widest.paise == 5 and found.widest.percent == 0


def test_an_open_both_sides_carry_over_is_not_dhans_habit():
    """Both opens are their own last close, and those differ: nothing is said of Dhan's way."""
    ours = {"A": _rows((0, 100, 100, 100, 102, 1, 0), (1, 102, 105, 102, 105, 1, 0))}
    theirs = {"A": _rows((0, 100, 103, 100, 103, 1, 0), (1, 103, 105, 103, 105, 1, 0))}

    found = measure(ours, theirs)

    assert (found.other_open, found.carried_open) == (1, 0)


def test_open_interest_one_side_does_not_know_is_not_compared():
    ours, theirs = _rows((0, *FLAT[:5], 0)), _rows((0, *FLAT[:5], 0))
    theirs["flags"] = FLAG_PRESENT | FLAG_VOLUME

    found = measure({"A": ours}, {"A": theirs})

    assert (found.minutes, found.with_oi, found.same_oi) == (1, 0, 0)
