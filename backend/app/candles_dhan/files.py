"""Small writes that a reader never sees half done, and that survive a power cut."""

from __future__ import annotations

import json
import os
from pathlib import Path

PARTIAL = ".partial"


def make_folder(path: Path) -> None:
    """Create a folder and its parents, each entered in its parent for good."""
    missing = []
    while not path.is_dir():
        missing.append(path)
        path = path.parent
    for folder in reversed(missing):
        folder.mkdir(exist_ok=True)
        sync_folder(folder.parent)


def sync_folder(path: Path) -> None:
    """A new or removed name is on the disk only once its folder is."""
    handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def write_beside(path: Path, data: bytes, mark: str = "") -> Path:
    """Write ``data`` in full under a partial name in the folder of ``path``."""
    make_folder(path.parent)
    partial = path.with_name(f"{path.name}{mark}{PARTIAL}")
    with partial.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return partial


def write_whole(path: Path, data: bytes) -> None:
    """Write beside ``path``, then rename over it."""
    os.replace(write_beside(path, data), path)
    sync_folder(path.parent)


def write_json(path: Path, value: object) -> None:
    write_whole(path, json.dumps(value).encode())


def read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None
