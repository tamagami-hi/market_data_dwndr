"""When the job may ask, and which day is over."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from dhan_world import IST

from app.candles_dhan.sessions import Pause, Sessions
from app.ops.market_overrides import MarketOverrides, SpecialSession

HOLIDAY = date(2026, 12, 25)  # a Friday
SESSIONS = Sessions(frozenset({HOLIDAY}))


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=IST)


@pytest.mark.parametrize(
    ("moment", "quiet"),
    [
        ("2026-12-28T08:58:59", False),
        ("2026-12-28T08:59:00", True),  # so that nothing is on its way at nine
        ("2026-12-28T09:00:00", True),
        ("2026-12-28T15:59:59", True),
        ("2026-12-28T16:00:00", False),
        ("2026-12-28T23:59:00", False),
        ("2026-12-25T11:00:00", False),  # a holiday
        ("2026-12-26T11:00:00", False),  # Saturday
        ("2026-12-27T11:00:00", False),  # Sunday
    ],
)
def test_nothing_is_asked_in_market_hours_of_a_trading_day(moment, quiet):
    assert SESSIONS.is_quiet(_at(moment)) is quiet


@pytest.mark.parametrize(
    ("moment", "session"),
    [
        ("2026-12-24T15:59:00", "2026-12-23"),
        ("2026-12-24T16:00:00", "2026-12-24"),
        ("2026-12-25T18:00:00", "2026-12-24"),
        ("2026-12-27T10:00:00", "2026-12-24"),
        ("2026-12-28T08:00:00", "2026-12-24"),
        ("2026-12-28T16:00:00", "2026-12-28"),
    ],
)
def test_the_last_session_is_the_last_trading_day_that_has_closed(moment, session):
    assert SESSIONS.last_closed(_at(moment)) == date.fromisoformat(session)


def test_sessions_are_counted_back_over_holidays_and_weekends():
    assert SESSIONS.sessions_back(_at("2026-12-28T17:00:00"), 0) == date(2026, 12, 28)
    assert SESSIONS.sessions_back(_at("2026-12-28T17:00:00"), 2) == date(2026, 12, 23)


@pytest.mark.parametrize(
    ("moment", "day"),
    [
        ("2026-12-28T20:00:00", "2026-12-25"),  # MCX may trade on NSE's holidays
        ("2026-12-28T23:55:59", "2026-12-25"),
        ("2026-12-28T23:56:00", "2026-12-28"),
        ("2026-12-29T03:00:00", "2026-12-28"),
        ("2026-12-27T12:00:00", "2026-12-25"),
    ],
)
def test_an_mcx_day_is_over_only_near_midnight(moment, day):
    assert SESSIONS.last_mcx_closed(_at(moment)) == date.fromisoformat(day)


@pytest.mark.parametrize(
    ("session", "last"),
    [
        ("2026-12-24", True),  # Friday the 25th is a holiday
        ("2026-12-28", False),
        ("2027-01-01", True),  # an ordinary Friday
    ],
)
def test_the_week_is_finished_before_a_break(session, last):
    assert SESSIONS.is_before_a_break(date.fromisoformat(session)) is last


@pytest.mark.parametrize(
    ("moment", "opens"),
    [
        ("2026-12-28T10:00:00", "2026-12-28T16:00:00"),
        ("2026-12-28T17:00:00", "2026-12-28T17:00:00"),
        ("2026-12-26T10:00:00", "2026-12-26T10:00:00"),
        ("2026-12-29T06:00:00", "2026-12-29T08:31:37"),
        ("2026-12-29T08:31:36", "2026-12-29T08:31:37"),
    ],
)
def test_after_the_quiet_hours_it_may_ask_from_four(moment, opens):
    assert SESSIONS.may_ask_from(_at(moment)) == _at(opens)


@pytest.mark.parametrize(
    ("moment", "pause"),
    [
        ("2026-12-29T05:59:59", None),
        ("2026-12-29T06:00:00", Pause.MORNING),
        ("2026-12-29T08:31:36", Pause.MORNING),
        ("2026-12-29T08:31:37", None),  # the 28 minutes before nine
        ("2026-12-29T12:00:00", Pause.MARKET),
        # A day without a market is free but for the operator's login.
        ("2026-12-25T07:29:59", None),
        ("2026-12-25T07:30:00", Pause.MORNING),
        ("2026-12-27T08:31:36", Pause.MORNING),
        ("2026-12-27T08:31:37", None),
        ("2026-12-25T12:00:00", None),
    ],
)
def test_the_night_ends_before_the_login_and_goes_on_with_the_token(moment, pause):
    assert SESSIONS.pause(_at(moment)) is pause


@pytest.mark.parametrize(
    ("moment", "until"),
    [
        ("2026-12-28T16:00:00", "2026-12-29T06:00:00"),
        ("2026-12-29T03:00:00", "2026-12-29T06:00:00"),
        ("2026-12-29T08:31:37", "2026-12-29T08:59:00"),
        ("2026-12-24T16:00:00", "2026-12-25T07:30:00"),  # a holiday follows
        ("2026-12-26T12:00:00", "2026-12-27T07:30:00"),
        ("2026-12-27T12:00:00", "2026-12-28T06:00:00"),
    ],
)
def test_it_asks_until_the_next_pause(moment, until):
    assert SESSIONS.asks_until(_at(moment)) == _at(until)


def test_a_pause_that_follows_another_at_once_is_one_pause():
    """A special session early in the day: its quiet hours begin before the token comes."""
    early = MarketOverrides(
        special_sessions=(SpecialSession.create("2026-12-29", "08:00", "09:00", "06:00"),)
    )

    class Dashboard:
        def load(self):
            return early

    sessions = Sessions(dashboard=Dashboard())

    assert sessions.pause(_at("2026-12-29T07:00:00")) is Pause.MORNING
    assert sessions.may_ask_from(_at("2026-12-29T07:00:00")) == _at("2026-12-29T16:00:00")
