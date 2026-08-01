# Copyright Ryan O'Connor 2026

"""Skip decision logic.

Kept free of curses and Apple Events so the rules that define the product can
be tested directly. The engine consumes `PlayerSnapshot` values and returns
`Decision` values; the caller performs the side effects and reports back
whether they succeeded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .config import Config
from .music import Library, PlayerSnapshot, Track


class SkipReason(Enum):
    """Why a track was skipped. Surfaced in the UI so the listener is never
    left wondering where a song went."""

    IN_LIBRARY = "already in your library"
    ARTIST_SATURATED = "you already own a lot by this artist"
    REJECTED = "you skipped this before"

    def describe(self) -> str:
        return self.value


class Action(Enum):
    NONE = "none"
    SKIP = "skip"


@dataclass(frozen=True)
class Decision:
    """What the caller should do about the current snapshot."""

    action: Action = Action.NONE
    reason: SkipReason | None = None

    @property
    def should_skip(self) -> bool:
        return self.action is Action.SKIP


@dataclass
class SessionStats:
    """Counters for the current listening session."""

    heard: int = 0
    skipped: int = 0
    kept: int = 0

    @property
    def surfaced(self) -> int:
        """Tracks that actually reached the listener."""

        return self.heard - self.skipped


@dataclass
class RadioEngine:
    """Decides which tracks to skip and tracks session state."""

    library: Library
    config: Config
    rejected_keys: set[str] = field(default_factory=set)

    override: bool = False
    stats: SessionStats = field(default_factory=SessionStats)

    #: Persistent ID of the track the engine is currently reasoning about.
    current_pid: str | None = None
    #: Persistent ID already acted on, so one track is never skipped twice.
    _decided_pid: str | None = None
    #: Consecutive skips without an intervening kept track.
    consecutive_skips: int = 0
    #: Set when the runaway guard trips; cleared when a track is kept.
    halted: bool = False
    last_skip_reason: SkipReason | None = None

    def on_snapshot(self, snapshot: PlayerSnapshot) -> Decision:
        """Evaluate a snapshot and decide whether to skip.

        Args:
            snapshot: Current state of the Music app.

        Returns:
            The action the caller should perform.
        """

        if not snapshot.is_playing_a_track:
            # Paused or stopped. `current track` stays populated while paused,
            # so without this the listener cannot pause on an owned track.
            return Decision()

        track = snapshot.track
        assert track is not None  # guaranteed by is_playing_a_track

        if track.persistent_id != self.current_pid:
            self.current_pid = track.persistent_id
            self._decided_pid = None
            self.stats.heard += 1
            self.last_skip_reason = None

        if self._decided_pid == track.persistent_id:
            return Decision()

        reason = self.evaluate(track)
        if reason is None:
            self._decided_pid = track.persistent_id
            self.consecutive_skips = 0
            self.halted = False
            return Decision()

        if self.halted:
            return Decision()

        self._decided_pid = track.persistent_id
        return Decision(Action.SKIP, reason)

    def evaluate(self, track: Track) -> SkipReason | None:
        """Return why `track` should be skipped, or `None` to keep it."""

        if self.override:
            return None
        if self.library.owns(track):
            return SkipReason.IN_LIBRARY
        if track.key in self.rejected_keys:
            return SkipReason.REJECTED
        threshold = self.config.artist_saturation_threshold
        if threshold > 0 and self.library.artist_track_count(track.artist) >= threshold:
            return SkipReason.ARTIST_SATURATED
        return None

    def note_skip_performed(self, reason: SkipReason) -> None:
        """Record a skip the caller successfully executed.

        Trips the runaway guard once too many tracks are skipped back to back,
        which is what stops a station made entirely of owned music from
        hammering Music indefinitely.
        """

        self.stats.skipped += 1
        self.consecutive_skips += 1
        self.last_skip_reason = reason
        if self.consecutive_skips >= self.config.max_consecutive_skips:
            self.halted = True

    def note_skip_failed(self) -> None:
        """Allow a retry on the next poll when a skip did not go through."""

        self._decided_pid = None

    def note_kept(self) -> None:
        """Record that the listener saved the current track."""

        self.stats.kept += 1

    def reject_current(self, track: Track) -> None:
        """Remember that the listener does not want to hear `track` again."""

        self.rejected_keys.add(track.key)

    def toggle_override(self) -> bool:
        """Flip override mode and clear any runaway halt.

        Returns:
            The new override state.
        """

        self.override = not self.override
        self.halted = False
        self.consecutive_skips = 0
        # Re-evaluate the current track under the new rule.
        self._decided_pid = None
        return self.override

    def resume(self) -> None:
        """Clear the runaway halt and resume skipping."""

        self.halted = False
        self.consecutive_skips = 0
        self._decided_pid = None
