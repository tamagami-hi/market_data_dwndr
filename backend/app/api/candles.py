"""The nightly candle job on the dashboard: ``GET /api/candles``.

Secret-free. The job writes what it is doing into a small file; this passes it on in a checked
shape, and says whether the job still gives a sign of life. The one thing it can change is how
many requests a day the job may send (``PUT /api/candles/requests``, with the operator's
credential like every write here). It never touches the job, which looks at that number itself,
and the live capture knows nothing of either.
"""

from __future__ import annotations

import logging
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.auth import OPERATOR_TOKEN_HEADER, _authorize
from app.ops import candle_requests
from app.ops.candle_progress import read_progress
from app.ops.candle_requests import RequestCap

logger = logging.getLogger(__name__)

SCHEMA = 1
# While it asks the job writes every few seconds. When Dhan's servers or the token service do
# not answer it can be silent for some minutes and still be at work.
SILENT_AFTER_MS = 10 * 60_000
# Past the moment at which it said it would go on.
LATE_AFTER_MS = 5 * 60_000
_STOPPED = "stopped"
# It says so once and then has nothing to do.
_NO_ACCOUNT = "no_account"

OperatorToken = Annotated[
    str | None, Header(alias=OPERATOR_TOKEN_HEADER, min_length=1, max_length=256)
]
Text = Annotated[str, Field(max_length=2_000)]
Count = Annotated[int, Field(ge=0)]


class _Read(BaseModel):
    """Another program's words: what is not known here is left out."""

    model_config = ConfigDict(extra="ignore")


class Step(_Read):
    step: Text
    done: Count
    of: Count
    with_candles: Count


class Current(Step):
    title: Text
    since_ms: Count


class Finished(Current):
    at_ms: Count


class Requests(_Read):
    today: Count = 0
    most: Count = 0
    per_second: float = 0
    fastest: float = 0
    refusals: Count = 0


class Week(_Read):
    monday: Text
    through: Text
    mcx_through: Text
    state: Text
    due: Count
    held: Count
    near_the_money: Count = 0
    missing: dict[Text, dict[Text, Count]] = Field(default_factory=dict)
    waiting_files: Count = 0
    soon: tuple[Count, Count] = (0, 0)
    since: Text | None = None


class Trouble(_Read):
    kind: Text
    count: Count
    names: list[Text] = Field(default_factory=list, max_length=100)


class Token(_Read):
    """How the Dhan token stands. The token itself never leaves the job."""

    state: Literal["held", "waiting", "refused", "none"]
    fetched_at_ms: Count | None = None
    ends_at_ms: Count | None = None
    next_at_ms: Count | None = None
    why: Text | None = None


class Hours(_Read):
    """The job's hours today. ``ends_at`` is when last night's download ended, ``ends_tomorrow``
    when tonight's does; without a market there is no other pause."""

    token_at: Text
    pause_from: Text
    pause_until: Text
    ends_at: Text
    ends_tomorrow: Text = "06:00"
    pauses_today: bool


class Progress(_Read):
    schema_version: Literal[1] = Field(alias="schema")
    version: Text
    written_at_ms: Count
    state: Literal["asking", "writing", "waiting", "quiet", "no_account", "stopped"]
    why: Text | None = None
    until_ms: Count | None = None
    pause: Literal["market", "morning"] | None = None
    token: Token | None = None
    hours: Hours | None = None
    session: Text | None = None
    mcx_day: Text | None = None
    writes_from: Text | None = None
    current: Current | None = None
    steps: list[Step] = Field(default_factory=list, max_length=50)
    recent: list[Finished] = Field(default_factory=list, max_length=100)
    requests: Requests = Field(default_factory=Requests)
    week: Week | None = None
    troubles: list[Trouble] = Field(default_factory=list, max_length=20)


class RequestsADay(BaseModel):
    """What the job may send in a day, as it is set, and what it may be set to."""

    value: int
    least: int = candle_requests.LEAST
    most: int = candle_requests.MOST
    documented: int = candle_requests.DOCUMENTED


class NewRequestsADay(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a_day: StrictInt = Field(ge=candle_requests.LEAST, le=candle_requests.MOST)


class CandlesStatus(BaseModel):
    now_ms: int
    # Whether the job gave a sign of life when it should have.
    is_alive: bool
    # The job's own words, or ``None`` if it never left any.
    progress: Progress | None
    # Why its words could not be understood.
    error: str | None = None
    requests_a_day: RequestsADay


def is_alive(progress: Progress, now_ms: int) -> bool:
    if progress.state == _STOPPED:
        return False
    if progress.state == _NO_ACCOUNT:
        return True
    silent_from = progress.written_at_ms + SILENT_AFTER_MS
    if progress.until_ms is not None:
        silent_from = max(silent_from, progress.until_ms + LATE_AFTER_MS)
    return now_ms <= silent_from


def _status(state_dir, now_ms: int) -> CandlesStatus:
    a_day = RequestsADay(value=_cap(state_dir).load())
    return CandlesStatus(now_ms=now_ms, requests_a_day=a_day, **_told(state_dir, now_ms))


def _cap(state_dir) -> RequestCap:
    return RequestCap(candle_requests.default_path(state_dir))


def _told(state_dir, now_ms: int) -> dict:
    """What the job says of itself, and whether it still does."""
    try:
        found = read_progress(state_dir)
        progress = Progress.model_validate(found) if found is not None else None
    except ValidationError as exc:
        logger.warning("the candle job's progress has another shape: %d errors", exc.error_count())
        error = "The candle job's progress has a shape this version does not know."
        return {"is_alive": False, "progress": None, "error": error}
    except ValueError as exc:
        error = f"The candle job's progress file is no use: {exc}."
        return {"is_alive": False, "progress": None, "error": error}
    alive = progress is not None and is_alive(progress, now_ms)
    return {"is_alive": alive, "progress": progress}


def _settings(request: Request):
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        raise HTTPException(status_code=503, detail="backend not configured")
    return settings


def _keep(state_dir, a_day: int) -> None:
    try:
        _cap(state_dir).save(a_day)
    except OSError as exc:
        logger.error("the candle job's requests a day could not be saved (%s)", exc)
        raise HTTPException(
            status_code=503, detail="the setting could not be written on the server"
        ) from exc
    logger.info("the candle job may send %d requests a day now", a_day)


def create_candles_router() -> APIRouter:
    router = APIRouter(prefix="/api/candles", tags=["candles"])

    @router.get("", response_model=CandlesStatus, response_model_by_alias=False)
    async def get_candles(request: Request) -> CandlesStatus:
        state_dir = _settings(request).state_dir
        return await run_in_threadpool(_status, state_dir, int(time.time() * 1_000))

    @router.put("/requests", response_model=CandlesStatus, response_model_by_alias=False)
    async def set_requests(
        request: Request, body: NewRequestsADay, operator_token: OperatorToken = None
    ) -> CandlesStatus:
        state_dir = _settings(request).state_dir
        service = getattr(request.app.state, "session_service", None)
        if service is None:
            raise HTTPException(status_code=503, detail="backend not configured")
        _authorize(service, operator_token)
        await run_in_threadpool(_keep, state_dir, body.a_day)
        return await run_in_threadpool(_status, state_dir, int(time.time() * 1_000))

    return router
