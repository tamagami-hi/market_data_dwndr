"""The candle job's requests a day: kept by the dashboard, read by the job."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_market_overrides import AUTH, OPERATOR_TOKEN

from app.api.candles import create_candles_router
from app.candles_dhan.settings import CandleSettings
from app.ops import candle_requests
from app.ops.candle_requests import DEFAULT, LEAST, MOST, RequestCap, default_path


@pytest.fixture(autouse=True)
def _look_each_time(monkeypatch):
    monkeypatch.setattr(candle_requests, "RECHECK_SECONDS", 0.0)


def test_what_one_side_saves_the_other_reads(tmp_path):
    path = tmp_path / "_calendar" / "candle_requests.json"
    job, dashboard = RequestCap(path), RequestCap(path)
    assert job.load() == DEFAULT == 100_000

    dashboard.save(85_000)
    assert job.load() == 85_000 == dashboard.load()
    # The job runs as another user, and is given the folder to read.
    assert path.stat().st_mode & 0o777 == 0o644 and path.parent.stat().st_mode & 0o777 == 0o755
    assert [p.name for p in path.parent.iterdir()] == [path.name]

    dashboard.save(MOST)
    assert job.load() == MOST


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{}", '{"a_day": "90000"}', '{"a_day": true}', '{"a_day": 5}', '{"a_day": 9e9}'],
)
def test_a_file_that_makes_no_sense_leaves_the_last_good_number(tmp_path, text):
    path = tmp_path / "candle_requests.json"
    cap = RequestCap(path)
    cap.save(70_000)
    assert cap.load() == 70_000

    path.write_text(text)
    os.utime(path, (1, 1))

    assert cap.load() == 70_000
    assert RequestCap(path).load() == DEFAULT


@pytest.mark.parametrize("value", [LEAST - 1, MOST + 1, 0, -1, True, 80_000.0, "80000", None])
def test_no_number_out_of_range_is_kept(tmp_path, value):
    with pytest.raises(ValueError, match="requests a day must be"):
        RequestCap(tmp_path / "x.json").save(value)
    assert list(tmp_path.iterdir()) == []


def test_the_job_finds_it_beside_its_copy_of_the_calendar(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MARKET_CALENDAR_FILE", str(tmp_path / "_calendar" / "market_calendar.json"))
    RequestCap(default_path(tmp_path / "_state")).save(77_000)

    assert CandleSettings().request_cap.load() == 77_000

    monkeypatch.delenv("MARKET_CALENDAR_FILE")
    assert CandleSettings().request_cap.load() == DEFAULT


# --- the dashboard's route ------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    settings = SimpleNamespace(
        state_dir=tmp_path / "live" / "_state",
        release_maintenance_token=SimpleNamespace(get_secret_value=lambda: OPERATOR_TOKEN),
    )
    settings.state_dir.mkdir(parents=True)
    app.state.settings, app.state.session_service = settings, SimpleNamespace(settings=settings)
    app.include_router(create_candles_router())
    return TestClient(app)


def _a_day(client) -> int:
    return client.get("/api/candles").json()["requests_a_day"]["value"]


def test_the_operator_changes_the_number(client, tmp_path):
    answer = client.put("/api/candles/requests", json={"a_day": 120_000}, headers=AUTH)

    assert answer.status_code == 200
    assert answer.json()["requests_a_day"] == {
        "value": 120_000,
        "least": 60_000,
        "most": 120_000,
        "documented": 100_000,
    }
    assert _a_day(client) == 120_000
    kept = tmp_path / "live" / "_calendar" / "candle_requests.json"
    assert json.loads(kept.read_text()) == {"a_day": 120_000}


@pytest.mark.parametrize("headers", [{}, {"X-Release-Maintenance-Token": "wrong"}])
def test_nobody_else_does(client, headers):
    answer = client.put("/api/candles/requests", json={"a_day": 90_000}, headers=headers)

    assert answer.status_code == 401
    assert _a_day(client) == DEFAULT


@pytest.mark.parametrize(
    "body", [{"a_day": 5}, {"a_day": MOST + 1}, {"a_day": "90000"}, {"a_day": 9e4}, {}, {"x": 1}]
)
def test_a_number_out_of_range_is_refused(client, body):
    assert client.put("/api/candles/requests", json=body, headers=AUTH).status_code == 422
    assert _a_day(client) == DEFAULT


def test_a_disk_that_does_not_take_it_is_told(client, monkeypatch):
    def fails(*_):
        raise OSError("no space left")

    monkeypatch.setattr(candle_requests.os, "replace", fails)

    answer = client.put("/api/candles/requests", json={"a_day": 90_000}, headers=AUTH)

    assert answer.status_code == 503 and "could not be written" in answer.json()["detail"]
    assert _a_day(client) == DEFAULT
