# Copyright Ryan O'Connor 2026

"""Persistence for rejected tracks and the cached library index.

Both stores fail soft. A corrupt or unwritable file costs the listener a
preference, which is never a good reason to refuse to start the radio.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from .config import default_data_dir


def rejections_path() -> Path:
    return default_data_dir() / "rejected.json"


def load_rejections(path: Path | None = None) -> set[str]:
    """Load persisted rejected track keys.

    Returns:
        The stored keys, or an empty set when absent or unreadable.
    """

    path = path or rejections_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if isinstance(raw, dict):
        raw = raw.get("keys", [])
    if not isinstance(raw, list):
        return set()
    return {item for item in raw if isinstance(item, str)}


def save_rejections(keys: Iterable[str], path: Path | None = None) -> bool:
    """Persist rejected track keys.

    Returns:
        True when the write succeeded.
    """

    path = path or rejections_path()
    payload = {"version": 1, "keys": sorted(keys)}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write via a temp file so an interrupted write cannot truncate the
        # existing list.
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temp.replace(path)
        return True
    except OSError:
        return False
