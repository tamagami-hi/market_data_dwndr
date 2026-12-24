"""One question to Dhan's candle endpoints, and what its refusals mean.

Every request passes the door first, which is shut in the market's hours. It is here, and
not only where the work is planned, so that no retry and no later caller can slip through.

A refusal about the contract ("no data present") is an answer like any other and is kept.
One about us (the token, the plan, the pace) or about Dhan's servers is raised, because
the same question can be asked again.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx

from app.candles_dhan.instruments import EQUITY, INDEX, Instrument
from app.token_service.client import USER_AGENT

BASE_URL = "https://api.dhan.co/v2"
INTRADAY = "/charts/intraday"
ROLLING = "/charts/rollingoption"
PROFILE = "/profile"
ROLLING_DATA = ("open", "high", "low", "close", "volume", "oi", "strike")
_SIDES = {"CE": "CALL", "PE": "PUT"}
_WEEKLY_FLAG = "W"

_TOKEN_CODES = frozenset({"DH-901", "807", "808", "809", "810"})
_BLOCKED_CODES = frozenset({"DH-902", "DH-903", "806"})
_WARNING_CODE = "805"
_RATE_CODES = frozenset({"DH-904", "RL001", _WARNING_CODE})
_CONTRACT_CODES = frozenset({"DH-905", "DH-907", "811", "812", "813", "814"})
_RATE_WORDS = "too many"
_ACTIVE = "active"
_NOT_ACTIVE = frozenset({"deactive", "deactivated", "inactive", "not active", "expired"})
_OK, _UNAUTHORIZED, _TOO_MANY = 200, 401, 429
# 88 days of minutes are about 3 MB.
MAX_ANSWER_BYTES = 64 * 1_024 * 1_024


class DhanError(Exception):
    """Dhan did not answer the question."""


class TokenRefused(DhanError):
    """The access token is not, or no longer, accepted."""


class Blocked(DhanError):
    """The account may not use the data API: no plan, or a segment not active."""


class RateLimited(DhanError):
    """Too many requests from this user."""


class BlockWarning(RateLimited):
    """Code 805: Dhan may block the account if the requests go on."""


class ServerTrouble(DhanError):
    """A server error, a timeout or an answer that is no data at all."""


@dataclass(frozen=True)
class Ask:
    path: str
    instrument: Instrument
    first: date
    last: date
    body: dict = field(compare=False)

    @classmethod
    def candles(cls, item: Instrument, first: date, last: date) -> Ask:
        """The 1-minute candles of whole days, ``first`` to ``last``."""
        body = {
            "securityId": str(item.security_id),
            "exchangeSegment": item.segment,
            "instrument": item.kind,
            "interval": "1",
            "oi": "false" if item.kind in (INDEX, EQUITY) else "true",
            "fromDate": first.isoformat(),
            # Dhan's end date is not part of the range.
            "toDate": (last + timedelta(days=1)).isoformat(),
        }
        return cls(INTRADAY, item, first, last, body)

    @classmethod
    def rolling(cls, item: Instrument, *, underlying_id: int, offset: int, day: date) -> Ask:
        """The strike ``offset`` places from the money on ``item``'s expiry day."""
        body = {
            "exchangeSegment": item.segment,
            "interval": "1",
            "securityId": str(underlying_id),
            "instrument": item.kind,
            "expiryFlag": "WEEK" if item.flag == _WEEKLY_FLAG else "MONTH",
            "expiryCode": "1",
            "strike": f"ATM{offset:+d}" if offset else "ATM",
            "drvOptionType": _SIDES[item.side],
            "requiredData": list(ROLLING_DATA),
            "fromDate": day.isoformat(),
            "toDate": (day + timedelta(days=1)).isoformat(),
        }
        return cls(ROLLING, item, day, day, body)


@dataclass(frozen=True)
class Reply:
    text: str
    # Dhan's code when it refused this contract or range.
    refusal: str | None = None


@dataclass(frozen=True)
class Account:
    """What Dhan says of the account. ``None``: nothing this job understands."""

    data_plan: str | None = None
    data_until: str | None = None

    @property
    def is_active(self) -> bool:
        return (self.data_plan or "").strip().lower() == _ACTIVE

    @property
    def is_refused(self) -> bool:
        """A plain no. A word this job does not know is none: a night costs too much."""
        return (self.data_plan or "").strip().lower() in _NOT_ACTIVE


class DhanClient:
    def __init__(self, door: Callable[[], None], http: httpx.Client | None = None) -> None:
        """``door`` raises when nothing may be sent now."""
        self._door = door
        self._http = http or _build_http()

    def ask(self, ask: Ask, token: str) -> Reply:
        return self._send("POST", ask.path, token, ask.body)

    def profile(self, token: str) -> Account:
        """Whether the token is accepted and the data plan active. It is no data request."""
        body = _parsed(self._send("GET", PROFILE, token).text)
        said = body if isinstance(body, dict) else {}
        return Account(_words(said.get("dataPlan")), _words(said.get("dataValidity")))

    def _send(self, method: str, path: str, token: str, body: dict | None = None) -> Reply:
        headers = {"access-token": token, "Accept": "application/json", "User-Agent": USER_AGENT}
        self._door()
        try:
            with self._http.stream(method, BASE_URL + path, json=body, headers=headers) as response:
                text = _read(response).decode("utf-8")
        except (httpx.HTTPError, UnicodeDecodeError) as exc:
            raise ServerTrouble(f"no answer ({type(exc).__name__})") from None
        return _judged(response.status_code, text)

    def close(self) -> None:
        self._http.close()


def _build_http() -> httpx.Client:
    timeout = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=30.0)
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)


def _read(response: httpx.Response) -> bytes:
    data = bytearray()
    for chunk in response.iter_bytes():
        data += chunk
        if len(data) > MAX_ANSWER_BYTES:
            raise ServerTrouble("an answer far larger than candles can be")
    return bytes(data)


def _judged(status: int, text: str) -> Reply:
    parsed = _parsed(text)
    body = parsed if isinstance(parsed, dict) else None
    if status == _OK and body is not None and _holds_candles(body):
        return Reply(text)
    code = _error_code(body or {})
    said = f"HTTP {status}, {code or 'no code'}"
    if code == _WARNING_CODE:
        raise BlockWarning(said)
    if status == _TOO_MANY or code in _RATE_CODES or _speaks_of_pace(body or {}):
        raise RateLimited(said)
    if code in _BLOCKED_CODES:
        raise Blocked(said)
    if code in _TOKEN_CODES or status == _UNAUTHORIZED:
        raise TokenRefused(said)
    if code in _CONTRACT_CODES:
        return Reply(text, code)
    if status == _OK and parsed is not None and code is None:
        # Data in a form this job does not know. It is kept as it came: on a contract's
        # last evening it may be the only copy there will ever be.
        return Reply(text)
    raise ServerTrouble(said)


def _words(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _parsed(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _holds_candles(body: dict) -> bool:
    data = body.get("data")
    return "timestamp" in body or (isinstance(data, dict) and bool({"ce", "pe"} & data.keys()))


def _error_code(body: dict) -> str | None:
    named = body.get("errorCode")
    if isinstance(named, str) and named:
        return named
    for part in ("data", "errors", "remarks"):
        inner = body.get(part)
        if isinstance(inner, dict):
            for key in inner:
                if str(key).isdigit():
                    return str(key)
    return None


def _speaks_of_pace(body: dict) -> bool:
    return _RATE_WORDS in str(body.get("errorMessage", "")).lower()
