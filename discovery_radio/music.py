# Copyright Ryan O'Connor 2026

"""Bridge to the macOS Music app.

Every call here is an Apple Event, which is expensive enough that the shape of
these queries dominates the app's responsiveness. Two rules follow:

* Fetch properties in bulk. Asking for `name of every track` returns the whole
  column in one event; looping `repeat with t in tracks` costs one event *per
  track per property* and takes roughly 460x longer on a real library.
* Fetch everything a decision needs in a single script. The poll below returns
  running state, player state, and full track metadata together rather than
  paying separate round trips.

Nothing in this module writes to stdout or stderr. The caller owns the
terminal, and a stray `print` while curses is drawing corrupts the display.
Failures raise `AppleScriptError` for the caller to surface however it likes.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from .matching import build_track_key, normalize_artist, normalize_persistent_id

#: Field separator inside one record. ASCII unit separator, which cannot occur
#: in a track title, so parsing stays unambiguous without escaping.
UNIT_SEPARATOR = "\x1f"
#: Separator between whole columns in the bulk library dump. ASCII record
#: separator.
RECORD_SEPARATOR = "\x1e"

DEFAULT_TIMEOUT_SECONDS = 30.0
#: The library dump is the one call that can legitimately take a while.
LIBRARY_TIMEOUT_SECONDS = 120.0


class AppleScriptError(RuntimeError):
    """Raised when `osascript` fails or returns something unparsable."""


class PlayerState(Enum):
    """Music's playback state, as reported by `player state`."""

    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"
    FAST_FORWARDING = "fast forwarding"
    REWINDING = "rewinding"

    @classmethod
    def parse(cls, raw: str) -> PlayerState:
        try:
            return cls(raw.strip().lower())
        except ValueError:
            return cls.STOPPED

    @property
    def is_active(self) -> bool:
        """Whether audio is actually moving.

        Skip decisions gate on this. `current track` remains populated while
        paused, so without this check the app skips tracks the listener
        deliberately paused on.
        """

        return self in (self.PLAYING, self.FAST_FORWARDING, self.REWINDING)


@dataclass(frozen=True)
class Track:
    """A single track as reported by Music."""

    name: str
    artist: str
    album: str
    persistent_id: str
    position: float = 0.0
    duration: float = 0.0

    @property
    def key(self) -> str:
        """The library-membership identity key for this track."""

        return build_track_key(self.name, self.artist)

    @property
    def display(self) -> str:
        return f"{self.name} · {self.artist}" if self.artist else self.name


@dataclass(frozen=True)
class PlayerSnapshot:
    """A complete view of Music's state from one Apple Event."""

    running: bool
    state: PlayerState = PlayerState.STOPPED
    track: Track | None = None

    @property
    def is_playing_a_track(self) -> bool:
        return self.running and self.state.is_active and self.track is not None


@dataclass(frozen=True)
class Library:
    """Normalized index of the listener's existing library."""

    track_keys: frozenset
    artist_counts: dict[str, int]

    def __contains__(self, key: str) -> bool:
        return key in self.track_keys

    def owns(self, track: Track) -> bool:
        return track.key in self.track_keys

    def artist_track_count(self, artist: str) -> int:
        """How many tracks the listener already owns by this artist."""

        return self.artist_counts.get(normalize_artist(artist), 0)

    def __len__(self) -> int:
        return len(self.track_keys)


class ScriptRunner(Protocol):
    """Executes AppleScript source and returns its stdout."""

    def run(self, script: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> str: ...


class OsascriptRunner:
    """Runs AppleScript by forking `osascript`.

    Dependency-free and always available. Each call costs a process spawn plus
    an Apple Event round trip, which is why the poll interval cannot usefully
    be driven below a few hundred milliseconds on this backend.
    """

    def run(self, script: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> str:
        try:
            result = subprocess.run(
                ["osascript", "-"],
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:  # pragma: no cover - platform guard
            raise AppleScriptError("osascript not found; macOS is required") from exc
        except subprocess.TimeoutExpired as exc:
            raise AppleScriptError(f"AppleScript timed out after {timeout:g}s") from exc

        if result.returncode != 0:
            detail = result.stderr.strip() or "unknown AppleScript error"
            raise AppleScriptError(f"AppleScript failed ({result.returncode}): {detail}")
        return result.stdout.strip("\n")


_LIBRARY_SCRIPT = """
set US to (ASCII character 31)
set RS to (ASCII character 30)
if not (application "Music" is running) then return ""
tell application "Music"
	set tid to AppleScript's text item delimiters
	set AppleScript's text item delimiters to US
	set nameColumn to (name of every track of library playlist 1) as text
	set artistColumn to (artist of every track of library playlist 1) as text
	set AppleScript's text item delimiters to tid
	return nameColumn & RS & artistColumn
end tell
"""

# `application "Music" is running` is evaluated by AppleScript itself and does
# not launch the app, unlike a bare `tell application "Music"`.
_SNAPSHOT_SCRIPT = """
set US to (ASCII character 31)
if not (application "Music" is running) then return "NOTRUNNING"
tell application "Music"
	set playerStatus to (player state as text)
	if not (exists current track) then return "NOTRACK" & US & playerStatus
	set t to current track
	try
		set pos to (player position as text)
	on error
		set pos to "0"
	end try
	try
		set albumName to (album of t) as text
	on error
		set albumName to ""
	end try
	set fields to {"OK", playerStatus, (name of t) as text, (artist of t) as text}
	set end of fields to albumName
	set end of fields to (persistent ID of t) as text
	set end of fields to pos
	set end of fields to (duration of t) as text
	set tid to AppleScript's text item delimiters
	set AppleScript's text item delimiters to US
	set payload to fields as text
	set AppleScript's text item delimiters to tid
	return payload
end tell
"""

_NEXT_TRACK_SCRIPT = """
if not (application "Music" is running) then return ""
tell application "Music" to next track
"""

_PREVIOUS_TRACK_SCRIPT = """
if not (application "Music" is running) then return ""
tell application "Music" to back track
"""


def _add_to_playlist_script(playlist_name: str) -> str:
    """Build a script that files the current track into a named playlist.

    `duplicate` is the operation that actually works for an Apple Music
    catalog track: it adds the track to the library and files it into the
    playlist in one step.

    Filing is skipped when a track of the same name and artist is already in
    the playlist, so pressing keep twice does not create a duplicate entry.
    """

    escaped = playlist_name.replace("\\", "\\\\").replace('"', '\\"')
    return f"""
if not (application "Music" is running) then return "NOTRUNNING"
tell application "Music"
	if not (exists current track) then return "NOTRACK"
	set t to current track
	set trackName to (name of t) as text
	set trackArtist to (artist of t) as text
	if not (exists playlist "{escaped}") then
		make new playlist with properties {{name:"{escaped}"}}
	else
		set matches to (every track of playlist "{escaped}" whose ¬
			name is trackName and artist is trackArtist)
		if (count of matches) > 0 then return "DUPLICATE"
	end if
	duplicate t to playlist "{escaped}"
	return "OK"
end tell
"""


def _parse_float(raw: str) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


class MusicController:
    """Typed operations against the Music app."""

    def __init__(self, runner: ScriptRunner | None = None) -> None:
        self._runner = runner or OsascriptRunner()

    def load_library(self) -> Library:
        """Read the whole library and index it for membership tests.

        Returns:
            A `Library`. Empty when Music is not running.

        Raises:
            AppleScriptError: If the query fails or returns malformed columns.
        """

        output = self._runner.run(_LIBRARY_SCRIPT, timeout=LIBRARY_TIMEOUT_SECONDS)
        if not output:
            return Library(frozenset(), {})

        columns = output.split(RECORD_SEPARATOR)
        if len(columns) != 2:
            raise AppleScriptError(
                f"library query returned {len(columns)} columns, expected 2"
            )

        names = columns[0].split(UNIT_SEPARATOR)
        artists = columns[1].split(UNIT_SEPARATOR)
        if len(names) != len(artists):
            raise AppleScriptError(
                f"library columns misaligned: {len(names)} names, {len(artists)} artists"
            )

        return build_library(names, artists)

    def snapshot(self) -> PlayerSnapshot:
        """Fetch running state, player state, and current track in one event.

        Raises:
            AppleScriptError: If the query fails or is unparsable.
        """

        output = self._runner.run(_SNAPSHOT_SCRIPT)
        return parse_snapshot(output)

    def next_track(self) -> None:
        """Advance playback to the next track."""

        self._runner.run(_NEXT_TRACK_SCRIPT)

    def previous_track(self) -> None:
        """Return playback to the previous track."""

        self._runner.run(_PREVIOUS_TRACK_SCRIPT)

    def add_current_to_playlist(self, playlist_name: str) -> bool:
        """Add the current track to `playlist_name`, creating it if needed.

        Returns:
            True when the track was filed, False when it was already there.

        Raises:
            AppleScriptError: If Music is not running, nothing is playing, or
                the track cannot be added.
        """

        result = self._runner.run(_add_to_playlist_script(playlist_name))
        status = result.strip()
        if status == "NOTRUNNING":
            raise AppleScriptError("Music is not running")
        if status == "NOTRACK":
            raise AppleScriptError("nothing is playing")
        return status != "DUPLICATE"


def build_library(names: Sequence[str], artists: Sequence[str]) -> Library:
    """Index parallel name and artist columns into a `Library`.

    Args:
        names: Track titles, positionally aligned with `artists`.
        artists: Track artists.

    Returns:
        A `Library` of normalized keys plus per-artist ownership counts.
    """

    keys = set()
    artist_counts: dict[str, int] = {}
    for name, artist in zip(names, artists):
        if not name.strip() and not artist.strip():
            continue
        keys.add(build_track_key(name, artist))
        normalized_artist = normalize_artist(artist)
        if normalized_artist:
            artist_counts[normalized_artist] = artist_counts.get(normalized_artist, 0) + 1
    return Library(frozenset(keys), artist_counts)


def parse_snapshot(output: str) -> PlayerSnapshot:
    """Parse the snapshot script's output into a `PlayerSnapshot`.

    Args:
        output: Raw stdout from `_SNAPSHOT_SCRIPT`.

    Returns:
        The parsed snapshot.

    Raises:
        AppleScriptError: If the payload does not match any known shape.
    """

    raw = output.strip()
    if not raw or raw == "NOTRUNNING":
        return PlayerSnapshot(running=False)

    fields: list[str] = raw.split(UNIT_SEPARATOR)
    tag = fields[0]

    if tag == "NOTRACK":
        state = PlayerState.parse(fields[1]) if len(fields) > 1 else PlayerState.STOPPED
        return PlayerSnapshot(running=True, state=state, track=None)

    if tag == "OK":
        if len(fields) < 8:
            raise AppleScriptError(
                f"snapshot returned {len(fields)} fields, expected 8"
            )
        _, state_raw, name, artist, album, persistent_id, position, duration = fields[:8]
        track = Track(
            name=name,
            artist=artist,
            album=album,
            persistent_id=normalize_persistent_id(persistent_id),
            position=_parse_float(position),
            duration=_parse_float(duration),
        )
        return PlayerSnapshot(
            running=True, state=PlayerState.parse(state_raw), track=track
        )

    raise AppleScriptError(f"unrecognized snapshot payload: {raw[:80]!r}")
