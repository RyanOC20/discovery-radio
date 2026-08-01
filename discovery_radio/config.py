# Copyright Ryan O'Connor 2026

"""User configuration and on-disk locations."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


def default_data_dir() -> Path:
    """Return the directory holding persistent state.

    Honours `DISCOVERY_RADIO_HOME` so tests and alternate profiles can redirect
    it without touching the real one.
    """

    override = os.environ.get("DISCOVERY_RADIO_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "discovery-radio"


@dataclass
class Config:
    """Tunable behaviour.

    Attributes:
        poll_interval_seconds: Delay between Music polls. Each poll costs an
            Apple Event round trip, so driving this much below ~0.25s on the
            subprocess backend buys latency but burns CPU.
        playlist_name: Playlist that saved discoveries are filed into.
        artist_saturation_threshold: Skip artists the listener already owns at
            least this many tracks by. Zero disables the rule.
        max_consecutive_skips: Runaway guard. After this many back-to-back
            skips the app stops skipping and asks for input, so a station made
            entirely of owned music cannot hammer Music forever.
        remember_rejections: Persist thumbs-down tracks across sessions.
    """

    poll_interval_seconds: float = 0.25
    playlist_name: str = "Discovery Radio"
    artist_saturation_threshold: int = 0
    max_consecutive_skips: int = 25
    remember_rejections: bool = True

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        """Load config from disk, falling back to defaults.

        A malformed or unreadable file yields defaults rather than an error;
        losing a preference is not worth refusing to start the radio.
        """

        path = path or (default_data_dir() / "config.json")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Config:
        """Build a config from a mapping, ignoring unknown keys."""

        fields = {f for f in cls.__dataclass_fields__}
        known = {k: v for k, v in raw.items() if k in fields}
        config = cls(**known)
        config.validate()
        return config

    def validate(self) -> None:
        """Clamp values that would break the run loop."""

        self.poll_interval_seconds = max(0.05, float(self.poll_interval_seconds))
        self.artist_saturation_threshold = max(0, int(self.artist_saturation_threshold))
        self.max_consecutive_skips = max(1, int(self.max_consecutive_skips))
        if not str(self.playlist_name).strip():
            self.playlist_name = "Discovery Radio"

    def save(self, path: Path | None = None) -> None:
        """Write the config to disk, creating parent directories."""

        path = path or (default_data_dir() / "config.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
