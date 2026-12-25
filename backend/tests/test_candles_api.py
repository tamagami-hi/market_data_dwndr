"""``GET /api/candles``: what the nightly candle job says of itself."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import candles
from app.api.candles import create_candles_router
from app.ops.candle_progress import MAX_BYTES, make_progress_folder, progress_path

NOW_MS = 1_800_000_000_000
MINUTE = 60_000


def _picture(**given) -> dict:
    return {
        "schema": 1,
        "version": "0.5.0",
        "written_at_ms": NOW_MS - 4_000,
        "state": "asking",
        "steps": [{"step": "futures", "done": 3, "of": 10, "with_candles": 2}],
        **given,
    }


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setattr(candles.time, "time", lambda: NOW_MS / 1_000)
    app = FastAPI()
    app.state.settings = SimpleNamespace(state_dir=tmp_path / "live" / "_state")
    app.state.settings.state_dir.mkdir(parents=True)
    make_progress_folder(app.state.settings.state_dir)
    app.include_router(create_candles_router())
    client = TestClient(app)

    def ask(picture=None) -> dict:
        path = progress_path(app.state.settings.state_dir)
        if picture is not None:
            path.write_text(picture if isinstance(picture, str) else json.dumps(picture))
        answer = client.get("/api/candles")
        assert answer.status_code == 200
        return answer.json()

    return ask


def test_a_job_that_never_ran_is_no_error(backend):
    found = backend()

    assert found.pop("requests_a_day")["value"] == 100_000
    assert found == {"now_ms": NOW_MS, "is_alive": False, "progress": None, "error": None}


def test_the_jobs_words_are_passed_on(backend):
    current = {"step": "futures", "title": "NSE and BSE", "done": 3, "of": 10}
    found = backend(_picture(current={**current, "with_candles": 2, "since_ms": 5}))

    assert found["is_alive"] is True
    assert found["progress"]["steps"][0]["of"] == 10
    assert found["progress"]["current"]["title"] == "NSE and BSE"


@pytest.mark.parametrize(
    ("given", "alive"),
    [
        ({"written_at_ms": NOW_MS - 2 * MINUTE}, True),
        ({"written_at_ms": NOW_MS - 9 * MINUTE}, True),
        ({"written_at_ms": NOW_MS - 11 * MINUTE}, False),
        # It said when it would go on, and that is still to come, or just past.
        ({"state": "waiting", "written_at_ms": 0, "until_ms": NOW_MS + MINUTE}, True),
        ({"state": "quiet", "written_at_ms": 0, "until_ms": NOW_MS - 2 * MINUTE}, True),
        ({"state": "waiting", "written_at_ms": 0, "until_ms": NOW_MS - 6 * MINUTE}, False),
        ({"state": "stopped"}, False),
        ({"state": "no_account", "written_at_ms": 0}, True),
    ],
)
def test_a_job_that_should_have_written_and_did_not_is_not_alive(backend, given, alive):
    assert backend(_picture(**given))["is_alive"] is alive


@pytest.mark.parametrize(
    "broken",
    [
        "{half",
        "[]",
        "[" * 100_000,
        _picture(schema=2),
        _picture(state="dancing"),
        _picture(steps=[{"step": "futures", "done": -1, "of": 1, "with_candles": 0}]),
        " " * (MAX_BYTES + 1),
    ],
)
def test_what_cannot_be_understood_is_said_and_never_a_server_error(backend, broken):
    found = backend(broken)

    assert found["progress"] is None and found["is_alive"] is False
    assert "candle job's progress" in found["error"]


def test_what_this_version_does_not_know_is_left_out(backend):
    found = backend(_picture(token="secret", current=None))

    assert "secret" not in json.dumps(found)


def test_without_settings_the_backend_says_so():
    app = FastAPI()
    app.include_router(create_candles_router())

    assert TestClient(app).get("/api/candles").status_code == 503


def test_a_folder_that_cannot_be_made_stops_nothing(tmp_path):
    (tmp_path / "live").write_text("a file in its place")

    make_progress_folder(tmp_path / "live" / "_state")
