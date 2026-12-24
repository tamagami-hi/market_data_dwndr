"""Fetching Dhan's public instrument list. It needs no account."""

from __future__ import annotations

from collections.abc import Callable

import httpx

from app.candles_dhan.instruments import LIST_URL, ListError
from app.token_service.client import USER_AGENT

# The list is about 40 MB; anything much larger is not the list.
MAX_LIST_BYTES = 200 * 1_024 * 1_024


def fetch_list(door: Callable[[], None], http: httpx.Client | None = None) -> bytes:
    """``door`` raises when nothing may be downloaded now."""
    door()
    owns = http is None
    client = http or httpx.Client(timeout=60.0, follow_redirects=False, trust_env=False)
    data = bytearray()
    try:
        with client.stream("GET", LIST_URL, headers={"User-Agent": USER_AGENT}) as response:
            if response.status_code != 200:
                raise ListError(f"HTTP {response.status_code}")
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_LIST_BYTES:
                    raise ListError("the list is far larger than it should be")
    except httpx.HTTPError as exc:
        raise ListError(f"no answer ({type(exc).__name__})") from exc
    finally:
        if owns:
            client.close()
    return bytes(data)
