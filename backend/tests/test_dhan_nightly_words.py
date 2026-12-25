"""The nightly report's words, and what stands in the way of the handover."""

from __future__ import annotations

import copy

import dhan_tree as market
import pytest
from test_dhan_build import _fyers_tree
from test_dhan_compare import _change

from app.candles_dhan.nightly.against import compare_day
from app.candles_dhan.nightly.night import Night
from app.candles_dhan.nightly.numbers import as_numbers, is_complete
from app.candles_dhan.nightly.standing import KNOWN, standing, table
from app.candles_dhan.nightly.words import percent, report, rupees, share

MON = market.DAYS[0]


@pytest.fixture(scope="module")
def _looked_at(tmp_path_factory) -> dict:
    """What a look at the invented market finds, with one share and one contract moved."""
    roots = [tmp_path_factory.mktemp(name) for name in ("ours", "theirs")]
    for root in roots:
        for name, data in {**_fyers_tree(), **_fyers_tree("mcx")}.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def move(symbol, rows):
        if symbol in ("NSE:M&M-EQ", "NSE:NIFTY26DEC25000CE"):
            rows["close"][1] += 5
            rows["open"][2] = rows["close"][1]
        return rows

    _change(roots[0], f"1MIN/EQUITY/NSE/2026/{MON}.bin.zst", move)
    _change(roots[0], f"1MIN/FNO/NSE/NIFTY/2026/{MON}.bin.zst", move)
    night = Night(1, True, (), (), (), 1.0, {}, is_before_the_lists=False)
    return as_numbers(compare_day(*roots, MON), night, look=3, looked_at=1_798_500_000.0)


@pytest.fixture
def day(_looked_at) -> dict:
    return copy.deepcopy(_looked_at)


def _on(day: dict, when: str) -> dict:
    return {**copy.deepcopy(day), "day": when}


def _clean(day: dict) -> dict:
    """The same day with nothing left to find."""
    clean = copy.deepcopy(day)
    clean["levels"], clean["expiring"]["awaited"] = {}, []
    clean["unreadable"] = clean["findings"] = {"count": 0, "names": []}
    clean["night"] |= {"with_mcx": True, "waiting": {"count": 0, "names": []}}
    for group in clean["groups"].values():
        group["unfinished"], group["not_ours"] = [], []
        for one in group["parts"].values():
            for name in ("alone_theirs", "lacking_busy", "not_listed"):
                one[name] = {"count": 0, "names": []}
            for name in ("only_theirs", "lacking_minutes", "not_answered"):
                one[name] = 0
            one["far_closes"] = one["far_lasts"] = one["fuller_lasts"] = 0
            one["far_highs_lows"], one["volume_ours"] = 0, one["volume_theirs"]
            one["same_high"] = one["same_low"] = one["days"]
    return clean


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (0, "0%"),
        (0.0091, "0.0091%"),
        (0.063, "0.063%"),
        (0.28, "0.28%"),
        (3.84, "3.8%"),
        (41.2, "41%"),
    ],
)
def test_a_per_cent_has_two_figures_that_mean_something(value, words):
    assert percent(value) == words


def test_a_share_is_all_only_if_it_is_every_single_one():
    assert share(999_999, 1_000_000) == "99.9%"
    assert share(5, 5) == "100%"
    assert share(0, 0) == "-"
    assert rupees(123_456) == "₹1,234.56"


def test_the_report_has_every_group_in_the_operators_order_and_fits_a_phone(day):
    text = report(day, standing([day]), table([day]))

    names = [line.strip("*") for line in text.splitlines() if line.startswith("**")]
    assert names[1:8] == [
        "NIFTY",
        "SENSEX",
        "India VIX",
        "Other indices",
        "Commodities",
        "F&O stocks",
        "Cash stocks",
    ]
    assert names[-1] == "In the way of 4 January"
    assert len(text.splitlines()) < 90
    assert "15:30 to 15:39" in text and "its own last close" in text


def test_a_group_with_nothing_to_compare_is_left_out(day):
    day["groups"]["Cash stocks"] |= {"parts": {}, "unfinished": ["all shares"]}

    text = report(day, [], "")

    assert "**Cash stocks**" not in text
    assert "left out:" in text and "Cash stocks" in text


def test_a_clean_day_leaves_only_what_is_to_be_decided(day):
    clean = _on(_clean(day), "2026-12-30")

    assert standing([clean]) == ["Nothing in the numbers", *KNOWN]


def test_before_the_first_expiry_evening_that_is_still_to_come(day):
    assert any("still to come" in line for line in standing([_clean(day)]))
    assert standing([]) == ["No day has been compared yet", *KNOWN]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"lacking_busy": {"count": 2, "names": ["NSE:X", "NSE:Y"]}}, "Dhan has nothing of these"),
        ({"only_theirs": 9_999_999}, "Minutes with a trade that Dhan lacks"),
        ({"lacking_minutes": 9_999_999}, "Minutes with a trade that Dhan lacks"),
        ({"minutes": 1_000, "far_closes": 11}, "Closes that are far apart, over 1 in 100"),
        ({"days": 100, "far_lasts": 2, "same_high": 100, "same_low": 100}, "options: 2 of 100"),
        (
            {"days": 100, "far_highs_lows": 2, "same_high": 98, "same_low": 98},
            "The day's high or low is far apart, over 1 in 100",
        ),
        ({"days": 3, "far_highs_lows": 1, "same_high": 2, "same_low": 3}, "options: 1 of 3"),
        (
            {"days": 100, "same_high": 94, "same_low": 99},
            "The day's high or low is the same in only",
        ),
        ({"volume_ours": 10_300, "volume_theirs": 10_000}, "options: 103.00%"),
        ({"volume_ours": 9_700, "volume_theirs": 10_000}, "Volume over 2 in 100 apart"),
    ],
)
def test_each_trouble_in_the_numbers_is_said_with_its_day_and_group(day, change, words):
    kept = _on(_clean(day), "2026-12-30")
    kept["groups"]["NIFTY"]["parts"]["options"] |= change

    [line, *_] = standing([kept])

    assert words in line and "30 Dec NIFTY options" in line


def test_what_expired_and_dhan_lacks_is_said(day):
    kept = _on(_clean(day), "2026-12-29")
    kept["expiring"] |= {
        "both": 10,
        "only_ours": 0,
        "only_theirs": {"count": 2, "names": ["NSE:NIFTY26DEC25000CE", "NSE:NIFTY26DEC25000PE"]},
        "awaited": ["BSE SENSEX"],
    }

    found = "\n".join(standing([kept]))

    assert "29 Dec: Dhan lacks 2 contracts that expired (NIFTY26DEC25000CE" in found
    assert "not in FYERS' files yet (BSE SENSEX)" in found


def test_a_contract_from_before_the_jobs_first_list_is_not_dhans_fault(day):
    kept = _on(_clean(day), "2026-12-30")
    options = kept["groups"]["SENSEX"]["parts"]["options"]

    options["too_old"] = 365
    assert not any("SENSEX options" in line for line in standing([kept]))
    assert "expired before the job had a list: 365 contracts" in report(kept, [], "")

    options["not_listed"] = {"count": 2, "names": ["BSE:A", "BSE:B"]}
    assert any("SENSEX options: 2" in line for line in standing([kept]))


def test_contracts_dhan_did_not_serve_on_their_last_evening_are_the_first_thing_said(day):
    kept = _on(_clean(day), "2026-12-29")
    unserved = {"count": 3, "names": ["NSE:NIFTY26DEC25000CE", "NSE:B", "NSE:C"]}
    kept["expiring"] |= {"listed": 14_000, "unserved": unserved, "awaited": ["NSE NIFTY"]}

    words = "Dhan did not serve 3 of 14,000 contracts to their last day (NIFTY26DEC25000CE"
    assert any(words in line for line in standing([kept]))
    text = report(kept, [], "")
    assert "no answer for the last day of 3" in text and "FYERS has not finished these" in text


def test_the_running_table_has_a_column_for_each_day_and_marks_what_is_not_finished(day):
    first, second = _on(_clean(day), "2026-12-28"), _on(_clean(day), "2026-12-29")
    second["groups"]["F&O stocks"]["unfinished"] = ["IDEA"]

    lines = table([second, first]).splitlines()

    assert lines[0] == "| Closes the same | 28 Dec | 29 Dec |"
    [stocks] = [line for line in lines if line.startswith("| F&O stocks")]
    assert stocks.count("%") == 2 and stocks.endswith("%* |")
    assert len(lines) == 9


@pytest.mark.parametrize(
    "change",
    [
        {"minutes": 1_000, "far_closes": 10},
        {"minutes": 10_000, "only_theirs": 6, "lacking_minutes": 4},
        {"alone_theirs": {"count": 4, "names": ["NSE:X"]}},  # a lot in the day's last minutes
        {"days": 100, "far_lasts": 9, "fuller_lasts": 8, "same_high": 100, "same_low": 100},
        {"days": 3, "same_high": 3, "same_low": 2},  # a tick, in one of three futures
        {"volume_ours": 10_190, "volume_theirs": 10_000},
        {"volume_ours": 5, "volume_theirs": 0},
    ],
)
def test_what_is_small_stays_in_the_report_and_out_of_the_way(day, change):
    kept = _on(_clean(day), "2026-12-30")
    kept["groups"]["NIFTY"]["parts"]["options"] |= change

    assert standing([kept])[0] == "Nothing in the numbers"


def test_an_index_has_no_volume_to_compare(day):
    kept = _on(_clean(day), "2026-12-30")
    kept["groups"]["NIFTY"]["parts"]["price"] |= {"volume_ours": 35, "volume_theirs": 1}
    assert standing([kept])[0] == "Nothing in the numbers"

    kept["groups"]["Cash stocks"]["parts"]["price"] |= {"volume_ours": 35, "volume_theirs": 1}
    assert "Cash stocks price: 3500.00%" in standing([kept])[0]


def test_the_report_says_where_dhan_counted_later_trades(day):
    kept = _clean(day)
    assert "The last price of the day: none is far apart" in report(kept, [], "")

    cash = kept["groups"]["Cash stocks"]["parts"]["price"]
    cash |= {"days": 2_894, "far_lasts": 49, "fuller_lasts": 47}

    text = report(kept, [], "")

    assert "The last price of the day: far apart for 49 instruments" in text
    assert "In 47 of them Dhan counted more trades in the last minute" in text


def test_of_a_day_before_the_first_list_nothing_is_said_about_an_expiry(day):
    kept = _clean(day)
    kept["expiring"] |= {"both": 0, "only_ours": 0, "listed": 0}
    assert "Expiry: nothing expired that day" in report(kept, [], "")

    kept["expiring"]["before_lists"] = True

    text = report(kept, [], "")
    assert "Expiry: not known, for the job had no list of that day" in text
    assert "nothing expired" not in text


def test_what_dhan_is_asked_once_a_week_is_said_to_be_not_compared(day):
    kept = _on(_clean(day), "2026-12-30")
    kept["groups"]["F&O stocks"]["parts"]["options"]["not_answered"] = 4_900

    assert "has not answered for them yet: 30 Dec 4,900 contracts" in standing([kept])[0]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (
            {"unreadable": {"count": 2, "names": ["CHAIN NSE NIFTY of Dhan: torn", "FNO NSE X"]}},
            "2 files cannot be read (CHAIN NSE NIFTY of Dhan: torn; FNO NSE X)",
        ),
        (
            {"findings": {"count": 1, "names": ["CHAIN BSE SENSEX: Dhan's is of 2027-01-07"]}},
            "not alike (CHAIN BSE SENSEX: Dhan's is of 2027-01-07)",
        ),
        ({"levels": {"NSE:TECHM-EQ": 50.0}}, "far apart all day: TECHM-EQ"),
    ],
)
def test_what_is_wrong_with_whole_files_or_prices_stands_in_the_way(day, change, words):
    kept = _on(_clean(day), "2026-12-30") | change

    assert any(words in line for line in standing([kept]))


def test_files_that_were_not_written_stand_in_the_way(day):
    kept = _on(_clean(day), "2026-12-30")
    names = ["EQUITY NSE 2026 2026-12-30: 1 not answered"]
    kept["night"]["waiting"] = {"count": 1, "names": names}

    found = standing([kept])

    assert "30 Dec: 1 files were not written (EQUITY NSE" in "\n".join(found)
    assert "Not compared in full yet: 30 Dec" in found


@pytest.mark.parametrize(
    "change",
    [
        lambda kept: kept["night"].update(with_mcx=False),
        lambda kept: kept["night"].update(waiting={"count": 1, "names": ["x"]}),
        lambda kept: kept["expiring"].update(awaited=["NSE NIFTY"]),
        lambda kept: kept.update(unreadable={"count": 1, "names": ["x"]}),
        lambda kept: kept["groups"]["F&O stocks"].update(unfinished=["IDEA"]),
        lambda kept: kept["groups"]["Cash stocks"].update(not_ours=["all shares"]),
    ],
)
def test_a_day_is_complete_only_if_nothing_at_all_is_awaited(day, change):
    kept = _clean(day)
    assert is_complete(kept)

    change(kept)

    assert not is_complete(kept)


def test_a_group_that_one_side_alone_has_is_not_left_out(day):
    kept = _clean(day)
    group = kept["groups"]["Commodities"]
    for one in group["parts"].values():
        one["minutes"], one["not_answered"] = 0, 12

    text = report(kept, [], "")

    assert "**Commodities**\n- Nothing to compare\n- Not asked of Dhan yet: 24" in text
