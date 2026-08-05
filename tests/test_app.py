# Copyright Ryan O'Connor 2026

"""Integration tests for the run loop, using fake Music and screen layers."""

from __future__ import annotations

import curses

from discovery_radio.app import Application, _display_changed
from discovery_radio.config import Config
from discovery_radio.engine import RadioEngine
from discovery_radio.music import (
    AppleScriptError,
    PlayerSnapshot,
    PlayerState,
    Track,
    build_library,
)
from discovery_radio.ui import MessageLevel


class FakeScreen:
    """Records rendered frames and replays a scripted key sequence."""

    def __init__(self, keys=()):
        self.keys = list(keys)
        self.frames = []
        self.flushed = 0
        self.restored = False

    def getch(self) -> int:
        return self.keys.pop(0) if self.keys else -1

    def flush_input(self) -> None:
        self.flushed += 1

    def render(self, view) -> None:
        self.frames.append(view)

    def restore(self) -> None:
        self.restored = True


class FakeController:
    """A `MusicController` stand-in driven by a scripted snapshot sequence."""

    def __init__(self, snapshots=(), error=None):
        self.snapshots = list(snapshots)
        self.error = error
        self.skips = 0
        self.added = []
        self.add_result = True
        self.add_error = None
        self.skip_error = None

    def snapshot(self):
        if self.error:
            raise self.error
        if not self.snapshots:
            return PlayerSnapshot(running=False)
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]

    def next_track(self):
        if self.skip_error:
            raise self.skip_error
        self.skips += 1

    def add_current_to_playlist(self, name):
        if self.add_error:
            raise self.add_error
        self.added.append(name)
        return self.add_result


def playing(name="Song", artist="Artist", pid="PID1", position=0.0):
    return PlayerSnapshot(
        running=True,
        state=PlayerState.PLAYING,
        track=Track(name, artist, "Album", pid, position, 200.0),
    )


def make_app(screen, controller, owned=(), **config_kwargs):
    config = Config(**config_kwargs)
    engine = RadioEngine(
        library=build_library([n for n, _ in owned], [a for _, a in owned]),
        config=config,
    )
    return Application(screen, controller, engine, config), engine


class TestPolling:
    def test_owned_track_triggers_a_skip(self):
        controller = FakeController([playing()])
        app, engine = make_app(FakeScreen(), controller, owned=[("Song", "Artist")])
        app._poll()
        assert controller.skips == 1
        assert engine.stats.skipped == 1

    def test_unowned_track_is_left_alone(self):
        controller = FakeController([playing()])
        app, _ = make_app(FakeScreen(), controller, owned=[("Other", "Someone")])
        app._poll()
        assert controller.skips == 0

    def test_applescript_failure_is_shown_not_raised(self):
        controller = FakeController(error=AppleScriptError("Music exploded"))
        app, _ = make_app(FakeScreen(), controller)
        app._poll()
        assert app._message is not None
        assert "Music exploded" in app._message.message.text
        assert app._message.message.level is MessageLevel.ERROR

    def test_failed_skip_is_retried_next_poll(self):
        controller = FakeController([playing()])
        controller.skip_error = AppleScriptError("nope")
        app, engine = make_app(FakeScreen(), controller, owned=[("Song", "Artist")])
        app._poll()
        assert engine.stats.skipped == 0
        controller.skip_error = None
        app._poll()
        assert controller.skips == 1


class TestKeepAndReject:
    def test_keep_files_the_track(self):
        controller = FakeController([playing()])
        app, engine = make_app(FakeScreen(), controller, playlist_name="Finds")
        app._poll()
        app._keep_current()
        assert controller.added == ["Finds"]
        assert engine.stats.kept == 1
        assert app._message.message.level is MessageLevel.SUCCESS

    def test_keeping_a_duplicate_does_not_count(self):
        controller = FakeController([playing()])
        controller.add_result = False
        app, engine = make_app(FakeScreen(), controller)
        app._poll()
        app._keep_current()
        assert engine.stats.kept == 0
        assert "Already in" in app._message.message.text

    def test_keep_with_nothing_playing_warns(self):
        app, _ = make_app(FakeScreen(), FakeController())
        app._keep_current()
        assert app._message.message.level is MessageLevel.WARNING

    def test_keep_failure_is_reported(self):
        controller = FakeController([playing()])
        controller.add_error = AppleScriptError("read only")
        app, engine = make_app(FakeScreen(), controller)
        app._poll()
        app._keep_current()
        assert engine.stats.kept == 0
        assert app._message.message.level is MessageLevel.ERROR

    def test_reject_skips_and_remembers(self):
        controller = FakeController([playing()])
        app, engine = make_app(FakeScreen(), controller)
        app._poll()
        app._reject_current()
        assert controller.skips == 1
        assert Track("Song", "Artist", "", "").key in engine.rejected_keys
        assert app._rejections_dirty is True

    def test_reject_with_nothing_playing_warns(self):
        app, _ = make_app(FakeScreen(), FakeController())
        app._reject_current()
        assert app._message.message.level is MessageLevel.WARNING


class TestInput:
    def test_quit_stops_the_loop(self):
        screen = FakeScreen([ord("q")])
        app, _ = make_app(screen, FakeController())
        app._handle_input()
        assert app._running is False

    def test_override_toggles_and_flushes(self):
        screen = FakeScreen([ord("o")])
        app, engine = make_app(screen, FakeController())
        app._handle_input()
        assert engine.override is True
        assert screen.flushed == 1

    def test_resize_requests_a_redraw(self):
        screen = FakeScreen([curses.KEY_RESIZE])
        app, _ = make_app(screen, FakeController())
        app._needs_redraw = False
        app._handle_input()
        assert app._needs_redraw is True

    def test_unknown_keys_are_ignored(self):
        screen = FakeScreen([ord("z")])
        app, _ = make_app(screen, FakeController())
        app._handle_input()
        assert app._running is True

    def test_uppercase_bindings_work(self):
        screen = FakeScreen([ord("O")])
        app, engine = make_app(screen, FakeController())
        app._handle_input()
        assert engine.override is True


class TestView:
    def test_music_not_running(self):
        app, _ = make_app(FakeScreen(), FakeController())
        assert app._build_view().status_line == "Music is not running"

    def test_paused_is_labelled(self):
        snapshot = PlayerSnapshot(
            running=True,
            state=PlayerState.PAUSED,
            track=Track("N", "A", "Al", "PID", 1.0, 2.0),
        )
        app, _ = make_app(FakeScreen(), FakeController([snapshot]))
        app._poll()
        assert app._build_view().status_line == "Paused"

    def test_playing_shows_track_details(self):
        app, _ = make_app(FakeScreen(), FakeController([playing()]))
        app._poll()
        view = app._build_view()
        assert view.status_line == "Now playing"
        assert view.track_title == "Song"
        assert view.track_album == "Album"
        assert view.show_progress is True

    def test_waiting_when_running_with_no_track(self):
        snapshot = PlayerSnapshot(running=True, state=PlayerState.STOPPED, track=None)
        app, _ = make_app(FakeScreen(), FakeController([snapshot]))
        app._poll()
        assert app._build_view().status_line == "Waiting for playback..."


class TestRedrawGating:
    def test_progress_redraws_only_when_the_second_changes(self):
        controller = FakeController([playing(position=10.2)])
        app, _ = make_app(FakeScreen(), controller)
        app._poll()
        app._needs_redraw = False
        app._refresh_progress()
        assert app._needs_redraw is True

        app._needs_redraw = False
        app._refresh_progress()
        assert app._needs_redraw is False, "identical second must not repaint"

    def test_paused_playback_does_not_repaint(self):
        snapshot = PlayerSnapshot(
            running=True,
            state=PlayerState.PAUSED,
            track=Track("N", "A", "Al", "PID", 5.0, 10.0),
        )
        app, _ = make_app(FakeScreen(), FakeController([snapshot]))
        app._poll()
        app._needs_redraw = False
        app._refresh_progress()
        assert app._needs_redraw is False


class TestDisplayChanged:
    def test_track_change(self):
        assert _display_changed(playing(pid="A"), playing(pid="B")) is True

    def test_same_track(self):
        assert _display_changed(playing(pid="A"), playing(pid="A")) is False

    def test_state_change(self):
        paused = PlayerSnapshot(
            running=True, state=PlayerState.PAUSED, track=playing().track
        )
        assert _display_changed(playing(), paused) is True

    def test_running_change(self):
        assert _display_changed(PlayerSnapshot(running=False), playing()) is True

    def test_track_appearing(self):
        empty = PlayerSnapshot(running=True, state=PlayerState.PLAYING, track=None)
        assert _display_changed(empty, playing()) is True
