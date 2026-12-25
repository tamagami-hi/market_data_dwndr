"""How many requests a day the candle job may send to Dhan, as the operator sets it.

The dashboard keeps it in the folder that the job is given to read, beside the copy of the
calendar. The job looks at it at every request, so a change counts at once and needs no
restart. Without the file, or with one that makes no sense, the last good value holds.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path

from app.ops.market_overrides import COPY_DIRNAME

logger = logging.getLogger(__name__)

FILENAME = "candle_requests.json"
# What Dhan documents for an account, all programs on it together.
DOCUMENTED = 100_000
DEFAULT = DOCUMENTED
# A monthly expiry's evening needs about 55,000, and what expires cannot be asked for later.
LEAST = 60_000
# Enough above Dhan's own number to see what it does there.
MOST = 120_000
RECHECK_SECONDS = 1.0
_FOLDER_MODE, _FILE_MODE = 0o755, 0o644


class RequestCap:
    def __init__(self, path: Path | None) -> None:
        """Without a ``path`` it is the default for good."""
        self._path = path
        self._value = DEFAULT
        self._seen: tuple[int, int] | None = None
        self._looked_at = float("-inf")

    def load(self) -> int:
        """Never raises: a night does not end for a faulty setting."""
        now = time.monotonic()
        if self._path is None or now - self._looked_at < RECHECK_SECONDS:
            return self._value
        self._looked_at = now
        try:
            stat = self._path.stat()
            seen = stat.st_mtime_ns, stat.st_size
            if seen != self._seen:
                self._seen = seen
                self._value = checked(json.loads(self._path.read_text())["a_day"])
        except FileNotFoundError:
            self._value, self._seen = DEFAULT, None
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            logger.warning(
                "the requests a day cannot be read (%s); it stays at %d",
                type(exc).__name__,
                self._value,
            )
        return self._value

    def save(self, a_day: int) -> int:
        """Raises ``ValueError`` for a number out of range and ``OSError`` for a full disk."""
        value = checked(a_day)
        if self._path is None:
            raise OSError("there is no place to keep it")
        folder = self._path.parent
        folder.mkdir(exist_ok=True)
        folder.chmod(_FOLDER_MODE)
        handle, partial = tempfile.mkstemp(dir=folder, prefix=f".{self._path.name}.")
        try:
            with os.fdopen(handle, "w") as file:
                json.dump({"a_day": value}, file)
            os.chmod(partial, _FILE_MODE)
            os.replace(partial, self._path)
        except OSError:
            Path(partial).unlink(missing_ok=True)
            raise
        self._looked_at = float("-inf")
        return value


def checked(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("the requests a day must be a whole number")
    if not LEAST <= value <= MOST:
        raise ValueError(f"the requests a day must be from {LEAST:,} to {MOST:,}")
    return value


def default_path(state_dir: Path) -> Path:
    return Path(state_dir).parent / COPY_DIRNAME / FILENAME
