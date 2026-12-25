"""FastAPI application entrypoint.

Serves a consolidated ``/health`` probe (per-component ok/degraded/dead status; 503 only
when a component is dead), the self-contained ``/monitor`` dashboard, the ``/api/auth``
routes (session status + automated login), and the ``/ws/{topic}`` WebSocket topics. At
startup it builds the session service and reports whether today's Kite session already
exists (resume) so a mid-day restart doesn't force a re-login.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from app import __version__
from app.api.auth import create_auth_router
from app.api.calendar import create_calendar_router
from app.api.candles import create_candles_router
from app.api.capture import create_capture_router
from app.api.health import create_health_router
from app.api.stats import create_stats_router
from app.api.status import create_status_router
from app.logging_config import configure_logging
from app.ws.routes import ConnectionManager, create_ws_router

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


def cors_origins() -> list[str]:
    """Allowed browser origins from env (``FRONTEND_URL``); empty if unconfigured."""
    try:
        from app.config import get_settings

        return get_settings().cors_origins
    except Exception:  # noqa: BLE001 - env-less (e.g. tests) -> no cross-origin allowed
        return []


def _init_session_service(app: FastAPI) -> None:
    """Build the session service from env; report resume state. Never raises."""
    app.state.settings = None
    try:
        from app.config import get_settings
        from app.session_service import SessionService

        settings = get_settings()
        configure_logging(settings.log_level)
        app.state.settings = settings

        from app.ops import candle_progress, market_overrides

        calendar_store = market_overrides.install_from_settings(settings)
        market_overrides.active_overrides()  # read once, and never an error, for the copy
        calendar_store.write_copy()
        candle_progress.make_progress_folder(settings.state_dir)
        service = SessionService(settings)
        app.state.session_service = service

        from app.api.capture import CaptureController
        from app.ops.automation import DailyAutomationService

        app.state.capture_controller = CaptureController(settings, service, app.state.ws_hub)
        _record_process_start(settings, service)
        app.state.daily_automation = DailyAutomationService(
            settings,
            service,
            app.state.capture_controller,
            hub=app.state.ws_hub,
        )

        status = service.status()
        if status["authenticated"]:
            logger.info(
                "resumed Kite session for %s (market phase: %s)",
                status["trading_date"],
                status["market_phase"],
            )
        else:
            logger.info(
                "no Kite session for %s yet — shared-token polling begins at %s IST; "
                "manual login remains available",
                status["trading_date"],
                settings.auth_poll_start,
            )
    except Exception as exc:  # noqa: BLE001 - unconfigured env shouldn't crash the app
        app.state.session_service = None
        app.state.capture_controller = None
        app.state.daily_automation = None
        logger.warning("session service not initialised (backend unconfigured): %s", exc)


def _record_process_start(settings, service) -> None:
    """One ``process_start`` per backend process in the day's incident ledger.

    The only honest restart count: a crash loop exits before any summary is written, so
    process starts have to be counted by the process that starts. Never raises.
    """
    import os

    from app.ops import incidents
    from app.session import now_ms

    incidents.record_incident(
        getattr(settings, "stats_dir", None),
        service.trading_date(),
        incidents.KIND_PROCESS_START,
        now_ms(),
        version=__version__,
        pid=os.getpid(),
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Resume state and run the broker/capture/EOD automation task."""
    _init_session_service(app)
    automation = getattr(app.state, "daily_automation", None)
    if automation is not None:
        automation.start()
    try:
        yield
    finally:
        if automation is not None:
            await automation.stop()
        controller = getattr(app.state, "capture_controller", None)
        if controller is not None and controller.running:
            await controller.stop()
        service = getattr(app.state, "session_service", None)
        if service is not None:
            service.close()


app = FastAPI(
    title="market_data_dwndr",
    version=__version__,
    summary="Zerodha Kite market-data downloader (capture only, no trading).",
    lifespan=lifespan,
)

# WebSocket broadcast hub (topics: market-data, stocks, capture-status, session,
# historical-jobs). The capture engine / monitor / broadcaster push frames here.
ws_hub = ConnectionManager()
app.state.ws_hub = ws_hub
app.state.session_service = None
app.state.capture_controller = None
app.state.daily_automation = None
app.state.settings = None

# CORS: the frontend runs on a different origin/port, so the browser needs the backend
# to allow its origin. Origins come from FRONTEND_URL in the environment (no hardcoded
# ports). WebSocket routes separately enforce the same FRONTEND_URL origin allow-list.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(create_ws_router(ws_hub))
app.include_router(create_auth_router())
app.include_router(create_calendar_router())
app.include_router(create_candles_router())
app.include_router(create_capture_router())
app.include_router(create_status_router())
app.include_router(create_stats_router())
app.include_router(create_health_router())


@app.get("/monitor", response_class=HTMLResponse, tags=["ui"])
async def monitor_page() -> str:
    """Serve the self-contained Capture Monitor dashboard (live WS telemetry)."""
    return (STATIC_DIR / "monitor.html").read_text(encoding="utf-8")
