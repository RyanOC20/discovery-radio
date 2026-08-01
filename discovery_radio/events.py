# Copyright Ryan O'Connor 2026

"""Playback sources.

A source is whatever the run loop asks for the current `PlayerSnapshot`. Two
exist:

`PollingSource` asks Music directly on a timer. It needs nothing beyond the
standard library, and its responsiveness is bounded by the poll interval plus
the ~240ms an Apple Event costs.

`NotificationSource` additionally observes `com.apple.Music.playerInfo`, the
distributed notification Music posts on every play, pause, and track change.
That payload carries name, artist, album, persistent ID, player state, and
duration, so track changes are seen the moment they happen instead of at the
next poll. It still keeps a slow heartbeat poll, because notifications cannot
report elapsed position and stop entirely when Music quits.

Both satisfy `PlaybackSource`, and `create_source` picks the best available.
`snapshot()` is cheap on either, so the run loop can call it every tick.
"""

from __future__ import annotations

import time
from typing import Protocol

from .music import AppleScriptError, MusicController, PlayerSnapshot, PlayerState, Track

#: Heartbeat interval when notifications are carrying track changes. Only
#: needs to be frequent enough to track elapsed position and notice Music
#: quitting, not to detect skips.
NOTIFICATION_HEARTBEAT_SECONDS = 3.0

#: How long to trust an extrapolated position before resyncing with Music.
POSITION_RESYNC_SECONDS = 10.0

#: Backoff after an AppleScript failure so a persistent problem does not spin.
ERROR_BACKOFF_SECONDS = 2.0

NOTIFICATION_NAME = "com.apple.Music.playerInfo"


class PlaybackSource(Protocol):
    """Supplies the current player state to the run loop."""

    def snapshot(self) -> PlayerSnapshot:
        """Return the best currently known state. Must be cheap to call."""
        ...

    def pump(self) -> None:
        """Service any underlying event machinery. Called every tick."""
        ...

    def wait(self, seconds: float) -> None:
        """Idle for `seconds`, servicing event machinery while waiting.

        The run loop calls this instead of sleeping, so a backend that has
        events to deliver can use the idle time to deliver them.
        """
        ...

    def take_error(self) -> AppleScriptError | None:
        """Return and clear the last error, if any."""
        ...

    def refresh_soon(self) -> None:
        """Request that the next `snapshot` re-reads from Music."""
        ...

    def close(self) -> None:
        """Release any resources."""
        ...

    @property
    def description(self) -> str:
        """Short label naming the backend, for the UI."""
        ...


class PollingSource:
    """Reads Music on a fixed interval."""

    def __init__(self, controller: MusicController, interval_seconds: float) -> None:
        self._controller = controller
        self._interval = interval_seconds
        self._cached = PlayerSnapshot(running=False)
        self._next_at = 0.0
        self._error: AppleScriptError | None = None

    @property
    def description(self) -> str:
        return "polling"

    def pump(self) -> None:
        return None

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def snapshot(self) -> PlayerSnapshot:
        now = time.monotonic()
        if now < self._next_at:
            return self._cached
        try:
            self._cached = self._controller.snapshot()
        except AppleScriptError as exc:
            self._error = exc
            self._next_at = now + ERROR_BACKOFF_SECONDS
            return self._cached
        self._next_at = time.monotonic() + self._interval
        return self._cached

    def take_error(self) -> AppleScriptError | None:
        error, self._error = self._error, None
        return error

    def refresh_soon(self) -> None:
        self._next_at = 0.0

    def close(self) -> None:
        return None


def persistent_id_from_notification(raw: object) -> str:
    """Convert a notification `PersistentID` to the AppleScript hex form.

    Music publishes the ID as a signed 64-bit integer but reports it through
    AppleScript as 16 uppercase hex digits. Matching the two requires
    reinterpreting the sign bit rather than formatting the negative value.

    Args:
        raw: The `PersistentID` value from the notification payload.

    Returns:
        A 16-character uppercase hex string, or an empty string if the value
        is not an integer.
    """

    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ""
    return f"{value & 0xFFFFFFFFFFFFFFFF:016X}"


def snapshot_from_notification(info: dict) -> PlayerSnapshot | None:
    """Build a snapshot from a `com.apple.Music.playerInfo` payload.

    Args:
        info: The notification `userInfo` dictionary.

    Returns:
        The parsed snapshot, or `None` when the payload carries no track.
    """

    if not info:
        return None

    state = PlayerState.parse(str(info.get("Player State", "stopped")))
    name = info.get("Name")
    if name is None:
        # A stop notification carries state but no track.
        return PlayerSnapshot(running=True, state=state, track=None)

    # `Total Time` is milliseconds.
    try:
        duration = float(info.get("Total Time", 0)) / 1000.0
    except (TypeError, ValueError):
        duration = 0.0

    track = Track(
        name=str(name),
        artist=str(info.get("Artist", "")),
        album=str(info.get("Album", "")),
        persistent_id=persistent_id_from_notification(info.get("PersistentID")),
        position=0.0,
        duration=duration,
    )
    return PlayerSnapshot(running=True, state=state, track=track)


class NotificationSource:
    """Observes Music's playerInfo notification, with a heartbeat poll.

    Track changes arrive by notification, so a skip fires as soon as Music
    switches tracks. The heartbeat supplies elapsed position, which the
    notification does not carry, and notices when Music quits, which stops
    notifications altogether.
    """

    def __init__(
        self,
        controller: MusicController,
        heartbeat_seconds: float = NOTIFICATION_HEARTBEAT_SECONDS,
    ) -> None:
        from Foundation import (  # noqa: PLC0415 - optional dependency
            NSDate,
            NSDistributedNotificationCenter,
            NSObject,
            NSRunLoop,
        )

        self._controller = controller
        self._heartbeat = heartbeat_seconds
        self._cached = PlayerSnapshot(running=False)
        self._next_heartbeat_at = 0.0
        self._error: AppleScriptError | None = None

        #: Wall clock reference for extrapolating elapsed position between
        #: heartbeats, so the progress bar advances without Apple Events.
        self._position_base = 0.0
        self._position_taken_at = time.monotonic()

        self._NSDate = NSDate
        self._NSRunLoop = NSRunLoop
        self._pending: list = []

        source = self

        class _Observer(NSObject):
            def handle_(self, note):  # noqa: N802 - ObjC selector
                info = note.userInfo()
                source._pending.append(dict(info) if info else {})

        self._observer = _Observer.alloc().init()
        self._center = NSDistributedNotificationCenter.defaultCenter()
        self._center.addObserver_selector_name_object_(
            self._observer, "handle:", NOTIFICATION_NAME, None
        )

    @property
    def description(self) -> str:
        return "notifications"

    def wait(self, seconds: float) -> None:
        """Idle by running the ObjC run loop, so notifications land promptly.

        A zero-length run loop pass does not reliably deliver a distributed
        notification, so spending the tick's idle time inside the run loop is
        what makes track changes arrive immediately rather than at the next
        heartbeat.
        """

        self._run_loop_for(seconds)
        self._drain()

    def pump(self) -> None:
        """Deliver anything already queued, without idling."""

        self._run_loop_for(0)
        self._drain()

    def _run_loop_for(self, seconds: float) -> None:
        self._NSRunLoop.currentRunLoop().runUntilDate_(
            self._NSDate.dateWithTimeIntervalSinceNow_(seconds)
        )

    def _drain(self) -> None:
        while self._pending:
            info = self._pending.pop(0)
            snapshot = snapshot_from_notification(info)
            if snapshot is None:
                continue
            self._apply_notification(snapshot)

    def _apply_notification(self, snapshot: PlayerSnapshot) -> None:
        previous = self._cached
        self._cached = snapshot

        same_track = (
            previous.track
            and snapshot.track
            and previous.track.persistent_id == snapshot.track.persistent_id
        )
        if same_track:
            # A pause or resume of the current track. Keep the elapsed time
            # rather than restarting the progress bar from zero.
            self._cached = PlayerSnapshot(
                running=snapshot.running,
                state=snapshot.state,
                track=self._with_position(snapshot.track, self._extrapolated()),
            )
            self._position_base = self._extrapolated()
        else:
            self._position_base = 0.0
        self._position_taken_at = time.monotonic()

    @staticmethod
    def _with_position(track: Track, position: float) -> Track:
        return Track(
            name=track.name,
            artist=track.artist,
            album=track.album,
            persistent_id=track.persistent_id,
            position=position,
            duration=track.duration,
        )

    def _extrapolated(self) -> float:
        """Estimate elapsed position from the last known baseline."""

        if not self._cached.state.is_active:
            return self._position_base
        return self._position_base + (time.monotonic() - self._position_taken_at)

    def snapshot(self) -> PlayerSnapshot:
        now = time.monotonic()
        if now >= self._next_heartbeat_at:
            self._heartbeat_poll(now)

        track = self._cached.track
        if track is None:
            return self._cached
        return PlayerSnapshot(
            running=self._cached.running,
            state=self._cached.state,
            track=self._with_position(track, self._extrapolated()),
        )

    def _heartbeat_poll(self, now: float) -> None:
        try:
            fresh = self._controller.snapshot()
        except AppleScriptError as exc:
            self._error = exc
            self._next_heartbeat_at = now + ERROR_BACKOFF_SECONDS
            return
        self._cached = fresh
        if fresh.track is not None:
            self._position_base = fresh.track.position
            self._position_taken_at = time.monotonic()
        self._next_heartbeat_at = time.monotonic() + self._heartbeat

    def take_error(self) -> AppleScriptError | None:
        error, self._error = self._error, None
        return error

    def refresh_soon(self) -> None:
        self._next_heartbeat_at = 0.0

    def close(self) -> None:
        with_suppress = getattr(self._center, "removeObserver_", None)
        if with_suppress is not None:
            self._center.removeObserver_(self._observer)


def create_source(
    controller: MusicController,
    poll_interval_seconds: float,
    prefer_notifications: bool = True,
) -> PlaybackSource:
    """Build the best playback source available on this machine.

    Falls back to polling when PyObjC is absent or the observer cannot be
    registered, so the app never depends on the optional package.

    Args:
        controller: Music bridge used for heartbeats and fallback polling.
        poll_interval_seconds: Interval for the polling backend.
        prefer_notifications: Set False to force the polling backend.

    Returns:
        A ready `PlaybackSource`.
    """

    if prefer_notifications:
        try:
            return NotificationSource(controller)
        except Exception:
            # ImportError when PyObjC is missing, and anything the ObjC
            # bridge raises if the observer cannot be registered. Neither is
            # worth failing to start over.
            pass
    return PollingSource(controller, poll_interval_seconds)
