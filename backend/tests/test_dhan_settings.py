"""The candle job's own settings: four DHAN_ values, together or not at all."""

from __future__ import annotations

import base64
from datetime import date

import pytest
from pydantic import ValidationError

from app.candles_dhan.settings import CandleSettings
from app.config import Settings

SEED = base64.b32encode(b"0123456789abcdefghij").decode()
FOUR = {
    "DHAN_CLIENT_ID": "1100000001",
    "DHAN_TOKEN_BROKER_TOTP_SEED": SEED,
    "DHAN_TOKEN_BROKER_CF_CLIENT_ID": "id.access",
    "DHAN_TOKEN_BROKER_CF_CLIENT_SECRET": "cf-secret",
}
URL = {"KITE_TOKEN_BROKER_URL": "https://broker.beonedge.in/api/v1/token"}


@pytest.fixture(autouse=True)
def _no_environment(monkeypatch):
    for name in (*FOUR, *URL, "DHAN_CANDLES_PATH", "DHAN_CANDLES_FROM", "MARKET_HOLIDAYS"):
        monkeypatch.delenv(name, raising=False)


def _settings(monkeypatch, **values) -> CandleSettings:
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return CandleSettings(_env_file=None)


def test_with_nothing_set_the_job_has_no_account(monkeypatch):
    settings = _settings(monkeypatch)

    assert settings.token_request() is None
    assert settings.dhan_candles_from is None


def test_blank_values_are_unset_as_compose_passes_them(monkeypatch):
    blank = {name: "" for name in (*FOUR, *URL, "DHAN_CANDLES_FROM", "DHAN_CANDLES_PATH")}

    settings = _settings(monkeypatch, **blank)

    assert settings.token_request() is None
    assert settings.dhan_candles_path.as_posix() == "/srv/data/DATA_DOWNLOADER/OHLC"


def test_the_four_values_and_the_url_make_a_request_for_dhan(monkeypatch):
    request = _settings(monkeypatch, **FOUR, **URL).token_request()

    assert (request.broker, request.client_id) == ("dhan", "1100000001")
    assert request.url == URL["KITE_TOKEN_BROKER_URL"]
    assert request.cf_client_secret == "cf-secret"


@pytest.mark.parametrize("missing", sorted(FOUR))
def test_three_of_the_four_are_refused_and_the_missing_one_is_named(monkeypatch, missing):
    three = {name: value for name, value in FOUR.items() if name != missing}

    with pytest.raises(ValidationError, match=f"missing {missing}"):
        _settings(monkeypatch, **three, **URL)


def test_the_four_need_the_shared_url(monkeypatch):
    with pytest.raises(ValidationError, match="KITE_TOKEN_BROKER_URL"):
        _settings(monkeypatch, **FOUR)


@pytest.mark.parametrize(
    "bad",
    [
        {"DHAN_TOKEN_BROKER_TOTP_SEED": "not base32!"},
        {"DHAN_CLIENT_ID": "11 0000"},
        {"KITE_TOKEN_BROKER_URL": "https://elsewhere.example/api/v1/token"},
        {"DHAN_CANDLES_FROM": "2 January"},
        {"MARKET_HOLIDAYS": "2026-12-25,yesterday"},
    ],
)
def test_a_bad_value_is_refused_without_showing_it(monkeypatch, bad):
    with pytest.raises(ValidationError) as refused:
        _settings(monkeypatch, **{**FOUR, **URL, **bad})

    text = "; ".join(error["msg"] for error in refused.value.errors(include_input=False))
    assert SEED not in text
    assert "cf-secret" not in text


def test_dates_are_read(monkeypatch):
    settings = _settings(
        monkeypatch,
        DHAN_CANDLES_FROM="2027-01-02",
        MARKET_HOLIDAYS="2026-12-25, 2027-01-26",
        MARKET_SPECIAL_SESSIONS="2027-01-31",
    )

    assert settings.dhan_candles_from == date(2027, 1, 2)
    assert settings.sessions.holidays == {date(2026, 12, 25), date(2027, 1, 26)}
    assert settings.sessions.special == {date(2027, 1, 31)}


def test_the_backend_ignores_a_bad_dhan_value_so_capture_always_starts(monkeypatch, tmp_path):
    monkeypatch.setenv("DHAN_TOKEN_BROKER_TOTP_SEED", "not base32!")

    settings = Settings(
        _env_file=None,
        kite_api_key="key",
        kite_api_secret="secret",
        market_data_path=tmp_path / "live",
        archive_data_path=tmp_path / "archive",
        http_port=9000,
        frontend_url="http://localhost:3000",
    )

    assert not any(name.startswith("dhan") for name in type(settings).model_fields)
