"""The Dhan token: kept until it ends, and never asked for with a refused code twice."""

from __future__ import annotations

import base64

import pytest

from app.candles_dhan.token import NoToken, TokenKeeper
from app.token_service.client import (
    NoTokenYet,
    TokenGrant,
    TokenRequest,
    TokenServiceError,
)

NOW = 1_800_000_000.0
DAY = 86_400
REQUEST = TokenRequest(
    url="https://broker.beonedge.in/api/v1/token",
    broker="dhan",
    client_id="1100000001",
    seed=base64.b32decode(base64.b32encode(b"0123456789abcdefghij")),
    cf_client_id="id.access",
    cf_client_secret="cf-secret",
)


class Clock:
    def __init__(self, now: float = NOW):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Service:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = 0

    def __call__(self, request, *, clock, sleep):
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _keeper(service, hold, clock=None) -> TokenKeeper:
    return TokenKeeper(REQUEST, hold, ask=service, clock=clock or Clock(), sleep=lambda _: None)


@pytest.fixture
def hold(tmp_path):
    return tmp_path / "_state" / "token-hold.json"


def _refusal(status, error, retry_after=None):
    return TokenServiceError("refused", status=status, error=error, retry_after=retry_after)


def test_one_token_serves_until_it_runs_out(hold):
    clock = Clock()
    service = Service(TokenGrant("A", NOW + DAY), TokenGrant("B", NOW + 2 * DAY))
    keeper = _keeper(service, hold, clock)

    assert [keeper.token(), keeper.token()] == ["A", "A"]
    clock.now = NOW + DAY - 30
    assert keeper.token() == "B"
    assert service.asked == 2


def test_a_token_dhan_refused_is_fetched_again(hold):
    service = Service(TokenGrant("A", None), TokenGrant("B", None))
    keeper = _keeper(service, hold)

    keeper.refused(keeper.token())

    assert keeper.token() == "B"


def test_a_late_refusal_of_an_older_token_does_not_drop_the_new_one(hold):
    service = Service(TokenGrant("A", None), TokenGrant("B", None))
    keeper = _keeper(service, hold)
    old = keeper.token()
    keeper.refused(old)
    assert keeper.token() == "B"

    keeper.refused(old)

    assert keeper.token() == "B"
    assert service.asked == 2


def test_the_same_token_again_is_not_used_and_is_asked_for_later(hold):
    service = Service(TokenGrant("A", None), TokenGrant("A", None))
    keeper = _keeper(service, hold)
    keeper.refused(keeper.token())

    with pytest.raises(NoToken, match="still hands out") as same:
        keeper.token()

    assert same.value.retry_at == NOW + 300


def test_a_wrong_code_is_not_sent_again_for_a_quarter_of_an_hour_even_after_a_restart(hold):
    clock = Clock()
    service = Service(_refusal(401, "unauthorized"), TokenGrant("A", None))

    with pytest.raises(NoToken) as refused:
        _keeper(service, hold, clock).token()
    assert refused.value.retry_at is None

    clock.now = NOW + 899
    with pytest.raises(NoToken, match="refused"):
        _keeper(service, hold, clock).token()
    assert service.asked == 1

    clock.now = NOW + 901
    assert _keeper(service, hold, clock).token() == "A"


@pytest.mark.parametrize("status", [302, 400, 403])
def test_any_answer_that_a_retry_cannot_mend_ends_the_session(hold, status):
    with pytest.raises(NoToken) as refused:
        _keeper(Service(_refusal(status, "unknown")), hold).token()

    assert refused.value.retry_at is None


@pytest.mark.parametrize(
    ("answer", "wait"),
    [
        (NoTokenYet("early", status=503, error="no_token_yet", retry_after=120), 120),
        (NoTokenYet("early", status=503, error="no_token_yet"), 300),
        (_refusal(429, "locked", 540), 540),
        (_refusal(429, "locked"), 600),
        (_refusal(429, "rate_limited"), 600),
        (_refusal(None, None), 60),
        (_refusal(502, "unknown"), 60),
    ],
)
def test_a_passing_refusal_says_when_to_ask_again(hold, answer, wait):
    with pytest.raises(NoToken) as later:
        _keeper(Service(answer), hold).token()

    assert later.value.retry_at == NOW + wait


def test_no_token_yet_is_not_asked_again_before_the_service_said(hold):
    clock = Clock()
    service = Service(NoTokenYet("none yet", retry_after=600), TokenGrant("A", None))
    keeper = _keeper(service, hold, clock)

    for ask in (keeper.renew, keeper.token):  # the morning's fetch, then a run that needs it
        with pytest.raises(NoToken) as later:
            ask()
        assert later.value.retry_at == NOW + 600
    assert service.asked == 1

    clock.now = NOW + 600
    assert keeper.token() == "A"


@pytest.mark.parametrize("error", ["locked", "rate_limited"])
def test_a_locked_source_is_left_alone_even_after_a_restart(hold, error):
    clock = Clock()
    service = Service(_refusal(429, error, 540), TokenGrant("A", None))
    with pytest.raises(NoToken):
        _keeper(service, hold, clock).token()

    clock.now = NOW + 500
    with pytest.raises(NoToken) as later:
        _keeper(service, hold, clock).token()
    assert (service.asked, later.value.retry_at) == (1, NOW + 540)

    clock.now = NOW + 541
    assert _keeper(service, hold, clock).token() == "A"


def test_an_odd_answer_to_a_good_code_is_no_refused_code(hold):
    service = Service(_refusal(200, None), TokenGrant("A", None))
    keeper = _keeper(service, hold)

    with pytest.raises(NoToken) as odd:
        keeper.token()

    assert odd.value.retry_at == NOW + 60
    assert not hold.exists()


def test_renew_fetches_even_while_the_old_token_lives(hold):
    service = Service(TokenGrant("A", NOW + DAY), TokenGrant("B", NOW + 2 * DAY))
    keeper = _keeper(service, hold)
    keeper.token()

    assert keeper.renew() == "B"
    assert keeper.token() == "B"


def test_nothing_secret_is_written_or_shown(hold):
    keeper = _keeper(Service(_refusal(401, "unauthorized")), hold)
    with pytest.raises(NoToken) as refused:
        keeper.token()

    text = f"{hold.read_text()} {refused.value} {keeper!r}"
    for secret in ("cf-secret", "0123456789", "1100000001"):
        assert secret not in text
