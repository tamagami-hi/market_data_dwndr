"""One question to Dhan's candle endpoints, and what each kind of answer means."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from app.candles_dhan.client import (
    Account,
    Ask,
    Blocked,
    BlockWarning,
    DhanClient,
    RateLimited,
    ServerTrouble,
    TokenRefused,
)
from app.candles_dhan.instruments import Instrument

OPTION = Instrument(
    "NSE", "NSE_FNO", 40123, "OPTIDX", "NIFTY", "", date(2026, 12, 29), 2_540_000, "CE", "M"
)
SPOT = Instrument("NSE", "IDX_I", 13, "INDEX", "NIFTY")


def _client(answer) -> tuple[DhanClient, list[httpx.Request]]:
    sent = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    http = httpx.Client(transport=httpx.MockTransport(respond))
    return DhanClient(lambda: None, http=http), sent


def _json(body, status=200) -> httpx.Response:
    return httpx.Response(status, json=body)


def test_a_contract_is_asked_by_dhans_own_columns_for_whole_days():
    client, sent = _client(_json({"timestamp": []}))

    client.ask(Ask.candles(OPTION, date(2026, 12, 1), date(2026, 12, 29)), "JWT")

    [request] = sent
    assert str(request.url) == "https://api.dhan.co/v2/charts/intraday"
    assert request.headers["access-token"] == "JWT"
    assert json.loads(request.content) == {
        "securityId": "40123",
        "exchangeSegment": "NSE_FNO",
        "instrument": "OPTIDX",
        "interval": "1",
        "oi": "true",
        "fromDate": "2026-12-01",
        "toDate": "2026-12-30",
    }


def test_open_interest_is_asked_for_contracts_alone():
    assert Ask.candles(SPOT, date(2026, 12, 1), date(2026, 12, 1)).body["oi"] == "false"


def test_the_answer_is_kept_word_for_word():
    text = '{"open":[1.50],  "timestamp":[1766999700],"é":null}'
    client, _ = _client(httpx.Response(200, content=text.encode()))

    reply = client.ask(Ask.candles(SPOT, date(2026, 12, 1), date(2026, 12, 1)), "JWT")

    assert reply.text == text
    assert reply.refusal is None


@pytest.mark.parametrize(
    ("answer", "raised"),
    [
        (_json({"errorType": "Invalid_Authentication", "errorCode": "DH-901"}, 401), TokenRefused),
        (_json({"errorCode": "DH-901", "errorMessage": "expired"}, 400), TokenRefused),
        (_json({"data": {"807": "Access token is expired"}, "status": "failed"}), TokenRefused),
        (_json({"errors": {"808": "Authentication Failed"}}, 401), TokenRefused),
        (httpx.Response(401), TokenRefused),
        (_json({"errorCode": "DH-902"}, 403), Blocked),
        (_json({"data": {"806": "Data APIs not Subscribed"}, "status": "failed"}), Blocked),
        (_json({"errorCode": "DH-903"}, 400), Blocked),
        (_json({"errorType": "Rate_Limit", "errorCode": "DH-904"}, 429), RateLimited),
        (_json({"errorCode": "RL001", "errorType": "RATE_LIMIT_ERROR"}), RateLimited),
        (_json({"data": {"805": "Too many requests"}, "status": "failed"}, 200), BlockWarning),
        (_json({"errorCode": "DH-905", "errorMessage": "Too many requests"}, 400), RateLimited),
        (httpx.Response(429, text="slow down"), RateLimited),
        (_json({"errorCode": "DH-908"}, 500), ServerTrouble),
        (httpx.Response(502, text="<html>"), ServerTrouble),
        (httpx.Response(200, text="<html>"), ServerTrouble),
        (_json({"errorCode": "DH-999"}), ServerTrouble),
        (_json({"unexpected": True}, 500), ServerTrouble),
        (httpx.Response(302, headers={"location": "https://elsewhere"}), ServerTrouble),
        (httpx.ReadTimeout("slow"), ServerTrouble),
        (httpx.ConnectError("down"), ServerTrouble),
    ],
)
def test_a_refusal_that_is_not_about_the_contract_is_raised(answer, raised):
    client, _ = _client(answer)

    with pytest.raises(raised):
        client.ask(Ask.candles(OPTION, date(2026, 12, 1), date(2026, 12, 1)), "JWT")


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (_json({"errorCode": "DH-907", "errorMessage": "no data present"}, 400), "DH-907"),
        (_json({"errorCode": "DH-905", "errorMessage": "bad securityId"}, 400), "DH-905"),
        (_json({"data": {"813": "Invalid SecurityId"}, "status": "failed"}, 400), "813"),
    ],
)
def test_a_refusal_about_the_contract_is_an_answer(answer, code):
    client, _ = _client(answer)

    reply = client.ask(Ask.candles(OPTION, date(2026, 12, 1), date(2026, 12, 1)), "JWT")

    assert reply.refusal == code
    assert json.loads(reply.text)


@pytest.mark.parametrize("body", [[1, 2], {"unexpected": True}, {"candles": []}])
def test_data_in_an_unknown_form_is_an_answer_to_keep(body):
    client, _ = _client(_json(body))

    reply = client.ask(Ask.candles(OPTION, date(2026, 12, 1), date(2026, 12, 1)), "JWT")

    assert json.loads(reply.text) == body
    assert reply.refusal is None


def test_an_answer_beyond_all_size_is_cut_off(monkeypatch):
    monkeypatch.setattr("app.candles_dhan.client.MAX_ANSWER_BYTES", 1_000)
    client, _ = _client(httpx.Response(200, content=b"[" + b"1," * 5_000))

    with pytest.raises(ServerTrouble, match="larger"):
        client.ask(Ask.candles(SPOT, date(2026, 12, 1), date(2026, 12, 1)), "JWT")


def test_an_error_never_carries_the_token():
    client, _ = _client(httpx.ConnectError("could not send SECRET-JWT"))

    with pytest.raises(ServerTrouble) as trouble:
        client.ask(Ask.candles(SPOT, date(2026, 12, 1), date(2026, 12, 1)), "SECRET-JWT")

    assert "SECRET-JWT" not in str(trouble.value)


def test_an_expired_option_is_asked_by_its_distance_from_the_money():
    ask = Ask.rolling(OPTION, underlying_id=13, offset=-3, day=date(2026, 12, 29))

    assert ask.path == "/charts/rollingoption"
    assert ask.body == {
        "exchangeSegment": "NSE_FNO",
        "interval": "1",
        "securityId": "13",
        "instrument": "OPTIDX",
        "expiryFlag": "MONTH",
        "expiryCode": "1",
        "strike": "ATM-3",
        "drvOptionType": "CALL",
        "requiredData": ["open", "high", "low", "close", "volume", "oi", "strike"],
        "fromDate": "2026-12-29",
        "toDate": "2026-12-30",
    }


def test_the_profile_tells_the_data_plan_and_is_no_candle_request():
    client, sent = _client(
        _json({"dhanClientId": "1", "dataPlan": "Active", "dataValidity": "2027-12-05 09:37:52.0"})
    )

    account = client.profile("JWT")

    [request] = sent
    assert (request.method, str(request.url)) == ("GET", "https://api.dhan.co/v2/profile")
    assert (request.headers["access-token"], request.content) == ("JWT", b"")
    assert account == Account("Active", "2027-12-05 09:37:52.0")
    assert not account.is_refused


@pytest.mark.parametrize(
    ("body", "refused"),
    [
        ({"dataPlan": "Deactive"}, True),
        ({"dataPlan": "active "}, False),
        ({"dataPlan": True}, False),  # not a form this job knows
        ({"dataPlan": "NA"}, False),
        ({"dataPlan": "Inactive"}, True),
        ({"status": "success"}, False),
        (["Active"], False),
    ],
)
def test_only_a_plain_no_about_the_plan_counts_as_one(body, refused):
    client, _ = _client(_json(body))

    assert client.profile("JWT").is_refused is refused


def test_a_token_the_profile_does_not_accept_is_a_refused_token():
    client, _ = _client(_json({"errorCode": "DH-901"}, 401))

    with pytest.raises(TokenRefused):
        client.profile("JWT")
