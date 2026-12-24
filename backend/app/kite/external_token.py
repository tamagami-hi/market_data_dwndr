"""Backend-only client for the Kite token held by the broker login service.

The service logs the Zerodha account in each morning. This module asks its token API
for ``KITE_USER_ID``'s token; the request itself, its limits and its refusals live in
:mod:`app.token_service.client`, which every broker shares.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from app.token_service.client import (
    KNOWN_ERRORS,
    MAX_ATTEMPTS,
    MAX_BROKER_RESPONSE_BYTES,
    STEP_MARGIN_SECONDS,
    USER_AGENT,
    NoTokenYet,
    TokenRequest,
    TokenServiceError,
    request_token,
)
from app.token_service.totp import TotpSeedError, decode_seed

__all__ = [
    "EXPECTED_BROKER",
    "KNOWN_ERRORS",
    "MAX_ATTEMPTS",
    "MAX_BROKER_RESPONSE_BYTES",
    "STEP_MARGIN_SECONDS",
    "USER_AGENT",
    "ExternalTokenError",
    "fetch_external_access_token",
    "token_broker_configured",
]

EXPECTED_BROKER = "kite"
# The name the login, session and API layers catch.
ExternalTokenError = TokenServiceError
_SETTING_NAMES = (
    "kite_token_broker_url",
    "kite_token_broker_cf_client_id",
    "kite_token_broker_cf_client_secret",
    "kite_token_broker_totp_seed",
)


def token_broker_configured(settings) -> bool:
    return all(getattr(settings, name, None) is not None for name in _SETTING_NAMES)


def fetch_external_access_token(
    settings,
    *,
    client=None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """Return today's token, or ``None`` when the service has none yet."""
    values = [getattr(settings, name, None) for name in _SETTING_NAMES]
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise ExternalTokenError("external token service configuration is incomplete")
    url, cf_client_id, cf_client_secret, seed_text = values
    user_id = (getattr(settings, "kite_user_id", None) or "").strip().upper()
    if not user_id:
        raise ExternalTokenError("external token service needs KITE_USER_ID")
    try:
        seed = decode_seed(seed_text.get_secret_value())
    except TotpSeedError as exc:
        raise ExternalTokenError("external token service TOTP seed is invalid") from exc
    request = TokenRequest(
        url=str(url),
        broker=EXPECTED_BROKER,
        client_id=user_id,
        seed=seed,
        cf_client_id=cf_client_id.get_secret_value(),
        cf_client_secret=cf_client_secret.get_secret_value(),
    )
    try:
        return request_token(request, client=client, clock=clock, sleep=sleep).access_token
    except NoTokenYet:
        return None
