"""The door every request to Dhan passes: shut in the market's hours, whoever asks."""

from __future__ import annotations

from datetime import date, datetime

import httpx
import pytest
from dhan_world import IST, Clock, FakeKeeper

from app.candles_dhan.asker import Asker, Halt, Job
from app.candles_dhan.client import Ask, DhanClient
from app.candles_dhan.fetch import fetch_list
from app.candles_dhan.instruments import Instrument
from app.candles_dhan.pace import Pace
from app.candles_dhan.sessions import ClosedHours, Sessions

HOLIDAY, BUDGET_SUNDAY = date(2026, 12, 25), date(2027, 1, 31)
SESSIONS = Sessions(frozenset({HOLIDAY}), special=frozenset({BUDGET_SUNDAY}))
SPOT = Instrument("NSE", "IDX_I", 13, "INDEX", "NIFTY")
ASK = Ask.candles(SPOT, date(2026, 12, 24), date(2026, 12, 24))


class Dhan:
    """The real client and the real list fetch, on a wire that only counts."""

    def __init__(self, now: str, status: int = 200):
        self.clock = Clock(datetime.fromisoformat(now).replace(tzinfo=IST).timestamp())
        self.sent: list[str] = []
        self.status = status
        self.http = httpx.Client(transport=httpx.MockTransport(self._answer))
        self.client = DhanClient(self.door, http=self.http)

    def door(self) -> None:
        SESSIONS.check_open(datetime.fromtimestamp(self.clock.now, IST))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request.url.path)
        return httpx.Response(self.status, json={"timestamp": [], "dataPlan": "Active"})


REACHES = {
    "candles": lambda dhan: dhan.client.ask(ASK, "JWT"),
    "profile": lambda dhan: dhan.client.profile("JWT"),
    "list": lambda dhan: fetch_list(dhan.door, http=dhan.http),
}


@pytest.mark.parametrize("what", REACHES)
@pytest.mark.parametrize(
    "moment",
    [
        "2026-12-28T08:59:00",  # a minute early, so that nothing is on its way at nine
        "2026-12-28T08:59:59",
        "2026-12-28T09:00:00",
        "2026-12-28T12:00:00",
        "2026-12-28T15:59:59",
        "2027-01-31T11:00:00",  # a Sunday on which the exchange trades
    ],
)
def test_nothing_is_sent_in_the_markets_hours(what, moment):
    dhan = Dhan(moment)

    with pytest.raises(ClosedHours) as shut:
        REACHES[what](dhan)

    assert dhan.sent == []
    assert (shut.value.until.hour, shut.value.until.minute) == (16, 0)


@pytest.mark.parametrize("what", REACHES)
@pytest.mark.parametrize(
    "moment",
    [
        "2026-12-28T05:59:59",
        "2026-12-28T08:31:37",
        "2026-12-28T08:58:59",
        "2026-12-28T16:00:00",
        "2026-12-25T07:00:00",
        "2026-12-25T11:00:00",  # an exchange holiday, a Friday
        "2026-12-26T11:00:00",  # Saturday
        "2026-12-27T11:00:00",  # Sunday
    ],
)
def test_outside_them_and_on_a_day_without_a_market_it_is(what, moment):
    dhan = Dhan(moment)

    REACHES[what](dhan)

    assert len(dhan.sent) == 1


@pytest.mark.parametrize("what", REACHES)
@pytest.mark.parametrize("moment", ["2026-12-28T06:00:00", "2026-12-28T08:31:36"])
def test_nothing_is_sent_between_six_and_the_token(what, moment):
    dhan = Dhan(moment)

    with pytest.raises(ClosedHours, match="early morning") as shut:
        REACHES[what](dhan)

    assert dhan.sent == []
    assert f"{shut.value.until:%H:%M:%S}" == "08:31:37"


def _asker(dhan: Dhan) -> Asker:
    pace = Pace(clock=dhan.clock, sleep=dhan.clock.sleep)
    # The asker's own check is taken away: the door alone has to hold.
    blind = Sessions(frozenset({date(2026, 12, 28)}))
    return Asker(
        dhan.client, FakeKeeper(), pace, blind, clock=dhan.clock, sleep=dhan.clock.sleep, workers=1
    )


def test_a_retry_that_would_fall_into_them_is_not_sent():
    dhan = Dhan("2026-12-28T08:58:50", status=500)

    with pytest.raises(Halt) as halt:
        list(_asker(dhan).outcomes([Job(SPOT, (ASK,))]))

    assert len(dhan.sent) == 2  # the question and its first retry; the next was due after 08:59
    assert "market's hours" in halt.value.reason
    assert datetime.fromtimestamp(halt.value.resume_at, IST).strftime("%H:%M") == "16:00"


def test_a_special_session_is_a_trading_day_in_every_way():
    saturday = datetime(2027, 1, 30, 11, 0, tzinfo=IST)
    evening = datetime(2027, 1, 31, 16, 0, tzinfo=IST)

    assert SESSIONS.last_closed(evening) == BUDGET_SUNDAY
    assert not SESSIONS.is_quiet(saturday)
    assert not SESSIONS.is_before_a_break(BUDGET_SUNDAY)  # Monday trades
    assert not SESSIONS.is_before_a_break(date(2027, 1, 30))
