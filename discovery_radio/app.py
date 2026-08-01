# Copyright Ryan O'Connor 2026

"""The run loop.

Responsibilities are split so the loop itself stays small: `MusicController`
talks to Music, `RadioEngine` decides, `Screen` draws. This module sequences
them and owns the timing.

Two timing rules matter. Input is drained every tick, well ahead of the poll
interval, so keys stay responsive even though each Apple Event blocks for
roughly a quarter second. And Music is polled on its own schedule rather than
once per tick, so input latency and Apple Event cost are decoupled.
"""

from __future__ import annotations

import contextlib
import curses
import time
from dataclasses import dataclass

from .config import Config
from .engine import RadioEngine
from .events import PlaybackSource, PollingSource, create_source
from .music import (
    AppleScriptError,
    Library,
    MusicController,
    PlayerSnapshot,
    PlayerState,
)
from .store import load_rejections, save_rejections
from .ui import Message, MessageLevel, Screen, ViewModel

#: How often the loop wakes to service input. Independent of the Music poll.
TICK_SECONDS = 0.03

#: How long a transient message stays on screen.
MESSAGE_TTL_SECONDS = 4.0

#: Backoff applied after an AppleScript failure so a persistent problem does
#: not spin the poll loop.
ERROR_BACKOFF_SECONDS = 2.0


@dataclass
class _Timed:
    message: Message
    expires_at: float


class Application:
    """Wires the controller, engine, and screen into a run loop."""

    def __init__(
        self,
        screen: Screen,
        controller: MusicController,
        engine: RadioEngine,
        config: Config,
        source: PlaybackSource | None = None,
    ) -> None:
        self._screen = screen
        self._controller = controller
        self._engine = engine
        self._config = config
        self._source = source or PollingSource(controller, config.poll_interval_seconds)

        self._running = True
        self._needs_redraw = True
        self._message: _Timed | None = None
        self._snapshot = PlayerSnapshot(running=False)
        self._rejections_dirty = False
        self._last_rendered_second = -1

    # -- messaging ---------------------------------------------------------

    def notify(self, text: str, level: MessageLevel = MessageLevel.INFO) -> None:
        """Show a transient message beneath the player."""

        self._notify(text, level)

    def _notify(self, text: str, level: MessageLevel = MessageLevel.INFO) -> None:
        expires_at = time.monotonic() + MESSAGE_TTL_SECONDS
        self._message = _Timed(Message(text, level), expires_at)
        self._needs_redraw = True

    def _expire_message(self) -> None:
        if self._message and time.monotonic() >= self._message.expires_at:
            self._message = None
            self._needs_redraw = True

    def _refresh_progress(self) -> None:
        """Redraw when the displayed elapsed time changes.

        The progress bar advances while nothing else does, but it only has
        one-second resolution. Redrawing every tick instead would repaint the
        identical frame ~33 times a second.
        """

        track = self._snapshot.track
        if track is None or not self._snapshot.state.is_active:
            return
        elapsed_second = int(track.position)
        if elapsed_second != self._last_rendered_second:
            self._last_rendered_second = elapsed_second
            self._needs_redraw = True

    # -- input -------------------------------------------------------------

    def _handle_input(self) -> None:
        """Drain buffered keys.

        Every branch sets `_needs_redraw` so the UI acknowledges input on the
        next frame rather than at the next poll.
        """

        while True:
            key = self._screen.getch()
            if key == -1:
                return

            if key == curses.KEY_RESIZE:
                # Without this the layout stays at the old geometry and the
                # display garbles after a window resize.
                self._needs_redraw = True
                continue

            if key in (ord("q"), ord("Q")):
                self._running = False
                return
            if key in (ord("o"), ord("O")):
                enabled = self._engine.toggle_override()
                self._notify(
                    "Override on: nothing will be skipped"
                    if enabled
                    else "Override off: skipping resumed",
                    MessageLevel.WARNING if enabled else MessageLevel.INFO,
                )
                self._screen.flush_input()
                continue
            if key in (ord("k"), ord("K")):
                self._keep_current()
                self._screen.flush_input()
                continue
            if key in (ord("x"), ord("X")):
                self._reject_current()
                self._screen.flush_input()
                continue
            if key in (ord("r"), ord("R")):
                self._engine.resume()
                self._notify("Skipping resumed")
                continue

    def _keep_current(self) -> None:
        """Save the current track to the discoveries playlist."""

        track = self._snapshot.track
        if track is None:
            self._notify("Nothing playing to keep", MessageLevel.WARNING)
            return
        try:
            added = self._controller.add_current_to_playlist(self._config.playlist_name)
        except AppleScriptError as exc:
            self._notify(f"Could not keep track: {exc}", MessageLevel.ERROR)
            return
        if not added:
            self._notify(f"Already in {self._config.playlist_name}")
            return
        self._engine.note_kept()
        self._notify(f"Saved to {self._config.playlist_name}", MessageLevel.SUCCESS)

    def _reject_current(self) -> None:
        """Skip the current track and remember never to surface it again."""

        track = self._snapshot.track
        if track is None:
            self._notify("Nothing playing to reject", MessageLevel.WARNING)
            return
        self._engine.reject_current(track)
        self._rejections_dirty = True
        try:
            self._controller.next_track()
        except AppleScriptError as exc:
            self._notify(f"Could not skip: {exc}", MessageLevel.ERROR)
            return
        self._notify("Rejected; you will not hear it again")

    # -- polling -----------------------------------------------------------

    def _poll(self) -> None:
        """Take the current state from the source and act on it.

        `snapshot()` is cheap on every backend: the source owns its own
        scheduling and returns a cached value between reads, so this runs
        every tick without costing an Apple Event every tick.
        """

        self._source.pump()
        snapshot = self._source.snapshot()

        error = self._source.take_error()
        if error is not None:
            self._notify(str(error), MessageLevel.ERROR)

        previous = self._snapshot
        self._snapshot = snapshot
        if _display_changed(previous, snapshot):
            self._needs_redraw = True

        decision = self._engine.on_snapshot(snapshot)
        if not decision.should_skip:
            return

        try:
            self._controller.next_track()
        except AppleScriptError as exc:
            self._engine.note_skip_failed()
            self._notify(f"Could not skip: {exc}", MessageLevel.ERROR)
            return

        self._engine.note_skip_performed(decision.reason)
        self._notify(f"Skipped: {decision.reason.describe()}")
        if self._engine.halted:
            self._notify(
                "Too many skips in a row; press r to resume", MessageLevel.WARNING
            )
        # Reflect the skip immediately rather than waiting for the next read.
        self._source.refresh_soon()

    # -- view --------------------------------------------------------------

    def _build_view(self) -> ViewModel:
        view = ViewModel(
            override=self._engine.override,
            halted=self._engine.halted,
            heard=self._engine.stats.heard,
            surfaced=self._engine.stats.surfaced,
            skipped=self._engine.stats.skipped,
            kept=self._engine.stats.kept,
            library_size=len(self._engine.library),
            message=self._message.message if self._message else None,
            last_skip_reason=self._engine.last_skip_reason,
        )

        snapshot = self._snapshot
        if not snapshot.running:
            view.status_line = "Music is not running"
            return view
        if snapshot.track is None:
            view.status_line = "Waiting for playback..."
            return view

        track = snapshot.track
        view.track_title = track.name
        view.track_artist = track.artist
        view.track_album = track.album
        view.position = track.position
        view.duration = track.duration
        view.show_progress = track.duration > 0

        if snapshot.state is PlayerState.PAUSED:
            view.status_line = "Paused"
        elif snapshot.state.is_active:
            view.status_line = "Now playing"
        else:
            view.status_line = "Stopped"
        return view

    # -- loop --------------------------------------------------------------

    def run(self) -> None:
        """Run until the listener quits."""

        try:
            while self._running:
                self._handle_input()
                if not self._running:
                    break

                self._poll()
                self._expire_message()
                self._refresh_progress()

                if self._needs_redraw:
                    self._screen.render(self._build_view())
                    self._needs_redraw = False

                # The source owns the idle wait so an event-driven backend can
                # deliver notifications during it instead of after it.
                self._source.wait(TICK_SECONDS)
        finally:
            self._source.close()
            self._flush_rejections()

    def _flush_rejections(self) -> None:
        if self._rejections_dirty and self._config.remember_rejections:
            save_rejections(self._engine.rejected_keys)


def _display_changed(before: PlayerSnapshot, after: PlayerSnapshot) -> bool:
    """Whether two snapshots differ in anything the screen shows."""

    if before.running != after.running or before.state is not after.state:
        return True
    if (before.track is None) != (after.track is None):
        return True
    if before.track and after.track:
        return before.track.persistent_id != after.track.persistent_id
    return False


def _load_startup_state(controller: MusicController, config: Config):
    """Load the library and any persisted rejections.

    Returns:
        `(library, rejected_keys, error_message)`.
    """

    rejected = load_rejections() if config.remember_rejections else set()
    try:
        library = controller.load_library()
    except AppleScriptError as exc:
        return Library(frozenset(), {}), rejected, str(exc)
    return library, rejected, None


def _curses_main(stdscr, controller: MusicController, config: Config) -> None:
    screen = Screen(stdscr)

    # Draw a loading frame first; on a large library the initial query is the
    # one operation slow enough to look like a hang.
    screen.render(ViewModel(status_line="Loading library..."))

    library, rejected, error = _load_startup_state(controller, config)
    engine = RadioEngine(library=library, config=config, rejected_keys=rejected)

    source = create_source(controller, config.poll_interval_seconds)
    app = Application(screen, controller, engine, config, source=source)
    if error:
        app.notify(f"Library unavailable: {error}", MessageLevel.ERROR)
    elif len(library) == 0:
        app.notify("Music is not running; start it to begin", MessageLevel.WARNING)

    try:
        app.run()
    finally:
        screen.restore()


def main() -> int:
    """Entry point.

    Returns:
        A process exit status.
    """

    config = Config.load()
    controller = MusicController()
    with contextlib.suppress(KeyboardInterrupt):
        curses.wrapper(_curses_main, controller, config)
    print("Exiting discovery radio.")
    return 0
