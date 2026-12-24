"""Tests for the token API client both brokers share."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from pydantic import AnyHttpUrl, TypeAdapter

from app.token_service.client import (
    NoTokenYet,
    TokenRequest,
    TokenServiceError,
    is_token_api_url,
    request_token,
)
from app.token_service.totp import code_for_step, decode_seed, step_at

URL = "https://broker.beonedge.in/api/v1/token"
SEED = base64.b32encode(b"0123456789abcdefghij").decode()
NOW = 1_800_000_010.0


class Service:
    """A token service that answers from a list and keeps what it was sent."""

    def __init__(self, *answers: httpx.Response | Exception):
        self.answers = list(answers)
        self.bodies: list[dict] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    def __init__(self, now: float = NOW):
        self.now = now
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _request(**changes) -> TokenRequest:
    values = {
        "url": URL,
        "broker": "dhan",
        "client_id": "1100000001",
        "seed": decode_seed(SEED),
        "cf_client_id": "id.access",
        "cf_client_secret": "cf-secret",
    }
    return TokenRequest(**{**values, **changes})


def _grant(**changes) -> httpx.Response:
    body = {"broker": "dhan", "client_id": "1100000001", "access_token": "JWT", "expires_in": 3600}
    return httpx.Response(200, json={**body, **changes})


def _ask(service: Service, clock: Clock | None = None, **changes):
    clock = clock or Clock()
    return request_token(_request(**changes), client=service.client, clock=clock, sleep=clock.sleep)


def test_a_grant_carries_the_token_and_when_it_ends():
    service = Service(_grant())

    grant = _ask(service)

    assert grant.access_token == "JWT"
    assert grant.expires_at == NOW + 3600
    code = code_for_step(decode_seed(SEED), step_at(NOW))
    assert service.bodies == [{"client_id": "1100000001", "totp": code}]


@pytest.mark.parametrize("expires_in", [None, "soon", -5, 0, True, 10**400])
def test_an_unreadable_lifetime_is_unknown_and_never_fails_the_grant(expires_in):
    grant = _ask(Service(_grant(expires_in=expires_in)))

    assert grant.access_token == "JWT"
    assert grant.expires_at is None


@pytest.mark.parametrize("changes", [{"broker": "kite"}, {"client_id": "1100000002"}])
def test_a_token_of_another_broker_or_account_is_refused(changes):
    with pytest.raises(TokenServiceError, match="another account"):
        _ask(Service(_grant(**changes)))


def test_a_wrong_code_is_sent_once_and_names_the_refusal():
    service = Service(httpx.Response(401, json={"error": "unauthorized"}))

    with pytest.raises(TokenServiceError) as refused:
        _ask(service)

    assert (refused.value.status, refused.value.error) == (401, "unauthorized")
    assert len(service.bodies) == 1


def test_no_token_yet_says_how_long_to_wait():
    answer = httpx.Response(503, json={"error": "no_token_yet"}, headers={"Retry-After": "120"})

    with pytest.raises(NoTokenYet) as early:
        _ask(Service(answer))

    assert early.value.retry_after == 120


def test_a_garbled_retry_after_never_costs_a_good_token():
    answer = httpx.Response(200, json=_grant().json(), headers={"Retry-After": b"\xb2"})

    assert _ask(Service(answer)).access_token == "JWT"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(401, content=b"x" * 9_000),
        httpx.Response(403, content=b"page", headers={"Content-Encoding": "br"}),
    ],
)
def test_a_refusal_in_an_odd_wrapping_is_still_a_refusal(answer):
    with pytest.raises(TokenServiceError) as refused:
        _ask(Service(answer))

    assert refused.value.status == answer.status_code


@pytest.mark.parametrize("header", ["soon", "-3", "", "99999999"])
def test_a_useless_retry_after_is_ignored(header):
    answer = httpx.Response(429, json={"error": "locked"}, headers={"Retry-After": header})

    with pytest.raises(TokenServiceError) as locked:
        _ask(Service(answer))

    assert locked.value.retry_after is None


def test_a_spent_code_waits_for_the_next_step():
    clock = Clock()
    service = Service(httpx.Response(409, json={"error": "code_already_used"}), _grant())

    assert _ask(service, clock).access_token == "JWT"
    assert service.bodies[0]["totp"] != service.bodies[1]["totp"]
    assert step_at(clock.now) == step_at(NOW) + 1


def test_no_secret_shows_in_a_request_a_grant_or_an_error():
    request, grant = _request(), _ask(Service(_grant()))
    with pytest.raises(TokenServiceError) as failed:
        _ask(Service(httpx.ConnectError("no route for cf-secret")))

    for text in (repr(request), repr(grant), str(failed.value)):
        assert "cf-secret" not in text
        assert "JWT" not in text
        assert "0123456789" not in text


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (URL, True),
        ("https://broker.beonedge.in:443/api/v1/token", True),
        ("http://broker.beonedge.in/api/v1/token", False),
        ("https://broker.elsewhere.in/api/v1/token", False),
        ("https://broker.beonedge.in/api/v1/token?next=1", False),
        ("https://user:pw@broker.beonedge.in/api/v1/token", False),
        ("https://broker.beonedge.in:8443/api/v1/token", False),
        ("https://broker.beonedge.in/", False),
    ],
)
def test_only_the_token_api_itself_is_an_allowed_address(url, allowed):
    assert is_token_api_url(TypeAdapter(AnyHttpUrl).validate_python(url)) is allowed
