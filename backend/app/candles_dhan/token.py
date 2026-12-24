"""Dhan's access token: held in memory, fetched again only when that can help.

Five wrong codes in ten minutes lock the source for ten, and the Kite token is fetched
from the same source. So a refused code puts a hold on disk, and no code is sent until
the hold is over, a restart of the container included.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from app.candles_dhan.files import read_json, write_json
from app.token_service.client import (
    NoTokenYet,
    TokenGrant,
    TokenRequest,
    TokenServiceError,
    request_token,
)

logger = logging.getLogger(__name__)

# Fetched again this long before the service says it ends.
END_MARGIN_SECONDS = 60.0
WRONG_CODE_HOLD_SECONDS = 15 * 60.0
LOCKED_SECONDS = 10 * 60.0
NOT_YET_SECONDS = 5 * 60.0
SAME_TOKEN_SECONDS = 5 * 60.0
UNREACHABLE_SECONDS = 60.0
ACCEPTED, SERVER_ERROR = 200, 500
# Refusals of the moment, not of the code.
_PASSING = ("locked", "rate_limited")


class NoToken(Exception):
    """No usable token now. ``retry_at`` is when asking again can help, or ``None``."""

    def __init__(self, message: str, retry_at: float | None) -> None:
        super().__init__(message)
        self.retry_at = retry_at


class TokenKeeper:
    def __init__(
        self,
        request: TokenRequest,
        hold_path: Path,
        *,
        ask: Callable[..., TokenGrant] = request_token,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._request = request
        self._hold_path = hold_path
        self._ask = ask
        self._clock = clock
        self._sleep = sleep
        self._grant: TokenGrant | None = None
        self._refused: str | None = None

    def token(self) -> str:
        grant = self._grant
        if grant is None or self._ends_soon(grant):
            return self.renew()
        return grant.access_token

    def refused(self, token: str) -> None:
        """Dhan refused ``token``: do not use it again."""
        self._refused = token
        if self._grant is not None and self._grant.access_token == token:
            self._grant = None

    def renew(self) -> str:
        """Fetch the account's token now."""
        self._check_hold()
        try:
            grant = self._ask(self._request, clock=self._clock, sleep=self._sleep)
        except TokenServiceError as exc:
            raise self._refusal(exc) from exc
        if grant.access_token == self._refused:
            raise NoToken(
                "the token service still hands out the token Dhan refused",
                self._clock() + SAME_TOKEN_SECONDS,
            )
        self._grant = grant
        logger.info("fetched a Dhan token")
        return grant.access_token

    def _ends_soon(self, grant: TokenGrant) -> bool:
        return (
            grant.expires_at is not None and self._clock() >= grant.expires_at - END_MARGIN_SECONDS
        )

    def _check_hold(self) -> None:
        hold = read_json(self._hold_path) or {}
        until = hold.get("until")
        if not isinstance(until, int | float) or self._clock() >= until:
            return
        if hold.get("why") in _PASSING:
            raise NoToken("the token service asked us to wait", until)
        raise NoToken(
            "the token service refused the last code; no other is sent for 15 minutes "
            "(check DHAN_CLIENT_ID and the seed)",
            None,
        )

    def _refusal(self, exc: TokenServiceError) -> NoToken:
        now = self._clock()
        if isinstance(exc, NoTokenYet):
            wait = exc.retry_after or NOT_YET_SECONDS
            return NoToken("the token service has no Dhan token yet today", now + wait)
        if exc.error in _PASSING:
            until = now + (exc.retry_after or LOCKED_SECONDS)
            write_json(self._hold_path, {"until": until, "why": exc.error})
            return NoToken(str(exc), until)
        if exc.status in (None, ACCEPTED) or exc.status >= SERVER_ERROR:
            return NoToken(str(exc), now + UNREACHABLE_SECONDS)
        write_json(self._hold_path, {"until": now + WRONG_CODE_HOLD_SECONDS, "why": exc.error})
        return NoToken(str(exc), None)
