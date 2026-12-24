"""One request to the broker login service's token API, for any broker's account.

The service logs each account in every morning and hands its token out at
``POST /api/v1/token``. A request passes Cloudflare Access with a service token
(``CF-Access-Client-Id`` / ``CF-Access-Client-Secret``) and the service's own
gate with ``{"client_id": ..., "totp": <code from the account's token API seed>}``.
A code is accepted once, so a second fetch in the same 30 s step waits for the
next step and sends a fresh code. Any other refusal is raised at once: wrong
codes sent in a loop lock the source out for every account.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import __version__
from app.token_service.totp import STEP_SECONDS, code_for_step, step_at

# The service's address; the subdomain lives only in the .env.
TOKEN_BROKER_HOST_SUFFIX = ".beonedge.in"
TOKEN_PATH = "/api/v1/token"

MAX_BROKER_RESPONSE_BYTES = 8 * 1_024
# One try, then a fresh code for each step a code was already spent in.
MAX_ATTEMPTS = 3
# Sent past the step boundary, so the next code is surely current.
STEP_MARGIN_SECONDS = 1.0
# A longer wait than this is not a wait the service documents.
MAX_RETRY_AFTER_SECONDS = 3_600
# No broker's token lives longer than some days.
MAX_LIFETIME_SECONDS = 30 * 86_400
USER_AGENT = f"market-data-dwndr/{__version__}"
# Error codes the token API documents; anything else is reported as "unknown".
KNOWN_ERRORS = frozenset(
    {
        "bad_request",
        "unauthorized",
        "code_already_used",
        "locked",
        "rate_limited",
        "no_token_yet",
        "not_configured",
    }
)


class TokenServiceError(Exception):
    """Raised when the token service cannot return a trustworthy result."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        error: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.error = error
        self.retry_after = retry_after


class NoTokenYet(TokenServiceError):
    """The service is up, but the account's morning login has not finished."""


@dataclass(frozen=True)
class TokenRequest:
    """Whose token to ask for, and what proves we may have it."""

    url: str
    broker: str
    client_id: str
    seed: bytes = field(repr=False)
    cf_client_id: str = field(repr=False)
    cf_client_secret: str = field(repr=False)


@dataclass(frozen=True)
class TokenGrant:
    access_token: str = field(repr=False)
    # Unix seconds, or None when the service did not say.
    expires_at: float | None


class _TokenResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    broker: str
    client_id: str
    access_token: Annotated[str, Field(min_length=1, max_length=2_048)]
    # Any: an odd lifetime must not cost a good token.
    expires_in: Any = None


class _ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    error: str | None = None


def is_token_api_url(url: Any) -> bool:
    """Whether ``url`` (a parsed pydantic URL) is the service's HTTPS token API."""
    return (
        url.scheme == "https"
        and bool(url.host)
        and url.host.endswith(TOKEN_BROKER_HOST_SUFFIX)
        and url.port in (None, 443)
        and url.path == TOKEN_PATH
        and url.query is None
        and url.fragment is None
        and url.username is None
        and url.password is None
    )


def _build_client() -> httpx.Client:
    timeout = httpx.Timeout(connect=3.0, read=5.0, write=5.0, pool=3.0)
    return httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    )


def request_token(
    request: TokenRequest,
    *,
    client=None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> TokenGrant:
    """Return the account's token. Raises ``NoTokenYet`` before its morning login."""
    headers = {
        "CF-Access-Client-Id": request.cf_client_id,
        "CF-Access-Client-Secret": request.cf_client_secret,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "User-Agent": USER_AGENT,
    }
    owns_client = client is None
    http = client or _build_client()
    try:
        spent_step: int | None = None
        for _ in range(MAX_ATTEMPTS):
            if spent_step is not None:
                sleep(_seconds_until_step(spent_step + 1, clock()))
            step = step_at(clock())
            code = code_for_step(request.seed, step)
            body = json.dumps({"client_id": request.client_id, "totp": code})
            status, content, retry_after = _post(http, request.url, headers, body.encode())
            if status == 200:
                return _grant_from(content, request, clock())
            error = _error_from(content)
            if status == 409 and error == "code_already_used":
                spent_step = step
                continue
            refused = NoTokenYet if (status, error) == (503, "no_token_yet") else TokenServiceError
            raise refused(
                f"external token service refused the request (HTTP {status}, {error})",
                status=status,
                error=error,
                retry_after=retry_after,
            )
        raise TokenServiceError(
            "external token service rejected every code as already used",
            status=409,
            error="code_already_used",
        )
    except TokenServiceError:
        raise
    except (httpx.HTTPError, ValidationError, ValueError, TypeError) as exc:
        raise TokenServiceError("external token service is unavailable or invalid") from exc
    finally:
        if owns_client:
            http.close()


def _seconds_until_step(step: int, now: float) -> float:
    wait = step * STEP_SECONDS - now + STEP_MARGIN_SECONDS
    return min(max(wait, 0.0), STEP_SECONDS + STEP_MARGIN_SECONDS)


def _post(http, url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes, float | None]:
    """POST and read a bounded, uncompressed body."""
    with http.stream("POST", url, headers=headers, content=body) as response:
        # The status goes with it: a refusal is one however it is wrapped.
        invalid = TokenServiceError(
            "external token service response is invalid", status=response.status_code
        )
        content_length = response.headers.get("content-length")
        if content_length and int(content_length) > MAX_BROKER_RESPONSE_BYTES:
            raise invalid
        content_encoding = response.headers.get("content-encoding")
        if content_encoding and content_encoding.lower() != "identity":
            raise invalid
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MAX_BROKER_RESPONSE_BYTES:
                raise invalid
        retry_after = _retry_after(response.headers.get("retry-after"))
        return response.status_code, bytes(content), retry_after


def _retry_after(text: str | None) -> float | None:
    if not text or not (text.isascii() and text.isdigit()):
        return None
    seconds = int(text)
    return float(seconds) if 0 < seconds <= MAX_RETRY_AFTER_SECONDS else None


def _grant_from(content: bytes, request: TokenRequest, now: float) -> TokenGrant:
    payload = _TokenResponse.model_validate_json(content)
    if payload.broker != request.broker or payload.client_id.upper() != request.client_id:
        raise TokenServiceError("external token service returned another account's token")
    token = payload.access_token.strip()
    if not token:
        raise TokenServiceError("external token service response is invalid")
    return TokenGrant(token, _expiry_from(payload.expires_in, now))


def _expiry_from(expires_in: object, now: float) -> float | None:
    if isinstance(expires_in, bool) or not isinstance(expires_in, int | float):
        return None
    return now + expires_in if 0 < expires_in <= MAX_LIFETIME_SECONDS else None


def _error_from(content: bytes) -> str:
    try:
        error = _ErrorResponse.model_validate_json(content).error
    except ValidationError:
        return "unknown"
    return error if error in KNOWN_ERRORS else "unknown"
