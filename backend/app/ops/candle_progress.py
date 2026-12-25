"""What the nightly candle job says it is doing: read here, shown on the dashboard.

The job runs in a container of its own, as another user, and shares nothing with the live
capture. This folder is where it leaves one small file. The backend makes the folder, open to
its own group, which the job's container is given; made by Docker it would belong to root, and
the job could not write into it. Nothing but the dashboard's page reads what is in it.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

PROGRESS_DIRNAME = "_candles"
PROGRESS_FILENAME = "progress.json"
_DIR_MODE = 0o775
MAX_BYTES = 1_048_576


def progress_path(state_dir: Path) -> Path:
    """Beside the state directory, not in it: the folder is given away whole."""
    return Path(state_dir).parent / PROGRESS_DIRNAME / PROGRESS_FILENAME


def make_progress_folder(state_dir: Path) -> None:
    """Never raises: the live capture starts with or without it."""
    folder = progress_path(state_dir).parent
    try:
        folder.mkdir(exist_ok=True)
        folder.chmod(_DIR_MODE)
    except OSError as exc:
        logger.warning("the candle job's progress folder could not be made (%s)", exc)


def read_progress(state_dir: Path) -> dict | None:
    """The job's last picture of itself, or ``None`` if it never left one.

    Raises ``ValueError`` for a file that is not one."""
    path = progress_path(state_dir)
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"it cannot be read ({exc.strerror})") from exc
    if len(data) > MAX_BYTES:
        raise ValueError("it is larger than a progress file can be")
    try:
        found = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError("it is not JSON") from exc
    if not isinstance(found, dict):
        raise ValueError("it is not a JSON object")
    return found
