# Copyright Ryan O'Connor 2026

"""Tests for the Music bridge's parsing and indexing.

These exercise the pure layer: no Apple Events are sent. The AppleScript
payload shapes here are copied from real `osascript` output.
"""

from __future__ import annotations

import pytest

from discovery_radio.music import (
    RECORD_SEPARATOR,
    UNIT_SEPARATOR,
    AppleScriptError,
    MusicController,
    PlayerState,
    Track,
    build_library,
    parse_snapshot,
)


class FakeRunner:
    """A `ScriptRunner` that replays canned output and records calls."""

    def __init__(self, output="", error: Exception | None = None):
        self.output = output
        self.error = error
        self.scripts: list[str] = []

    def run(self, script: str, timeout: float = 30.0) -> str:
        self.scripts.append(script)
        if self.error:
            raise self.error
        return self.output


def snapshot_payload(*fields: str) -> str:
    return UNIT_SEPARATOR.join(fields)


class TestPlayerState:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("playing", PlayerState.PLAYING),
            ("paused", PlayerState.PAUSED),
            ("stopped", PlayerState.STOPPED),
            ("fast forwarding", PlayerState.FAST_FORWARDING),
            ("  PAUSED  ", PlayerState.PAUSED),
        ],
    )
    def test_parses_known_states(self, raw, expected):
        assert PlayerState.parse(raw) is expected

    def test_unknown_state_falls_back_to_stopped(self):
        assert PlayerState.parse("teleporting") is PlayerState.STOPPED

    @pytest.mark.parametrize(
        "state,active",
        [
            (PlayerState.PLAYING, True),
            (PlayerState.FAST_FORWARDING, True),
            (PlayerState.REWINDING, True),
            (PlayerState.PAUSED, False),
            (PlayerState.STOPPED, False),
        ],
    )
    def test_is_active(self, state, active):
        assert state.is_active is active


class TestParseSnapshot:
    def test_music_not_running(self):
        snap = parse_snapshot("NOTRUNNING")
        assert snap.running is False
        assert snap.track is None
        assert snap.is_playing_a_track is False

    def test_empty_output_means_not_running(self):
        assert parse_snapshot("").running is False

    def test_running_with_no_current_track(self):
        snap = parse_snapshot(snapshot_payload("NOTRACK", "stopped"))
        assert snap.running is True
        assert snap.state is PlayerState.STOPPED
        assert snap.track is None

    def test_full_track(self):
        snap = parse_snapshot(
            snapshot_payload(
                "OK",
                "playing",
                "I Just Might",
                "Bruno Mars",
                "The Romantic",
                "805c88b3277e62de",
                "29.632999420166",
                "212.0",
            )
        )
        assert snap.running is True
        assert snap.state is PlayerState.PLAYING
        assert snap.is_playing_a_track is True
        track = snap.track
        assert track.name == "I Just Might"
        assert track.artist == "Bruno Mars"
        assert track.album == "The Romantic"
        assert track.persistent_id == "805C88B3277E62DE"
        assert track.position == pytest.approx(29.633, rel=1e-4)
        assert track.duration == pytest.approx(212.0)

    def test_paused_track_is_not_playing(self):
        """The bug this guards: `current track` is populated while paused."""
        snap = parse_snapshot(
            snapshot_payload("OK", "paused", "N", "A", "Al", "PID", "1.0", "2.0")
        )
        assert snap.track is not None
        assert snap.is_playing_a_track is False

    def test_title_containing_separator_lookalikes_is_safe(self):
        snap = parse_snapshot(
            snapshot_payload(
                "OK", "playing", "A||B - C", "X & Y", "Al", "PID", "0", "1"
            )
        )
        assert snap.track.name == "A||B - C"

    def test_unparsable_position_defaults_to_zero(self):
        snap = parse_snapshot(
            snapshot_payload("OK", "playing", "N", "A", "Al", "PID", "missing value", "x")
        )
        assert snap.track.position == 0.0
        assert snap.track.duration == 0.0

    def test_truncated_payload_raises(self):
        with pytest.raises(AppleScriptError, match="expected 8"):
            parse_snapshot(snapshot_payload("OK", "playing", "N"))

    def test_unknown_payload_raises(self):
        with pytest.raises(AppleScriptError, match="unrecognized"):
            parse_snapshot("WAT")


class TestBuildLibrary:
    def test_indexes_keys_and_artist_counts(self):
        lib = build_library(
            ["Yesterday", "Help!", "Crazy"],
            ["The Beatles", "Beatles, The", "Gnarls Barkley"],
        )
        assert len(lib) == 3
        # Both spellings of the same band collapse to one artist bucket.
        assert lib.artist_track_count("The Beatles") == 2
        assert lib.artist_track_count("Gnarls Barkley") == 1

    def test_membership_uses_normalized_keys(self):
        lib = build_library(["Let It Be"], ["Beatles, The"])
        catalog_track = Track("Let It Be (2011 Remaster)", "The Beatles", "", "PID")
        assert lib.owns(catalog_track)

    def test_unowned_track(self):
        lib = build_library(["Let It Be"], ["The Beatles"])
        assert not lib.owns(Track("Purity", "A$AP Rocky", "", "PID"))

    def test_skips_fully_blank_rows(self):
        lib = build_library(["", "Real"], ["", "Artist"])
        assert len(lib) == 1


class TestMusicControllerParsing:
    def test_load_library_parses_columns(self):
        payload = (
            UNIT_SEPARATOR.join(["Yesterday", "Help!"])
            + RECORD_SEPARATOR
            + UNIT_SEPARATOR.join(["The Beatles", "The Beatles"])
        )
        lib = MusicController(FakeRunner(payload)).load_library()
        assert len(lib) == 2

    def test_load_library_when_music_not_running(self):
        lib = MusicController(FakeRunner("")).load_library()
        assert len(lib) == 0

    def test_misaligned_columns_raise(self):
        payload = (
            UNIT_SEPARATOR.join(["A", "B"]) + RECORD_SEPARATOR + "OnlyOneArtist"
        )
        with pytest.raises(AppleScriptError, match="misaligned"):
            MusicController(FakeRunner(payload)).load_library()

    def test_wrong_column_count_raises(self):
        with pytest.raises(AppleScriptError, match="expected 2"):
            MusicController(FakeRunner("no separators here")).load_library()

    def test_add_to_playlist_escapes_quotes(self):
        runner = FakeRunner("OK")
        MusicController(runner).add_current_to_playlist('My "Best" List')
        assert '\\"Best\\"' in runner.scripts[0]

    def test_add_to_playlist_reports_success(self):
        assert MusicController(FakeRunner("OK")).add_current_to_playlist("X") is True

    def test_add_to_playlist_reports_duplicate(self):
        """Pressing keep twice must not file the track twice."""
        controller = MusicController(FakeRunner("DUPLICATE"))
        assert controller.add_current_to_playlist("X") is False

    def test_add_to_playlist_surfaces_no_track(self):
        with pytest.raises(AppleScriptError, match="nothing is playing"):
            MusicController(FakeRunner("NOTRACK")).add_current_to_playlist("X")

    def test_add_to_playlist_surfaces_not_running(self):
        with pytest.raises(AppleScriptError, match="not running"):
            MusicController(FakeRunner("NOTRUNNING")).add_current_to_playlist("X")


class TestNoTerminalWrites:
    """The bridge must never write to the terminal that curses owns."""

    def test_failure_raises_instead_of_printing(self, capsys):
        controller = MusicController(FakeRunner(error=AppleScriptError("boom")))
        with pytest.raises(AppleScriptError):
            controller.snapshot()
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
