# Copyright Ryan O'Connor 2026

"""Tests for skip decision logic."""

from __future__ import annotations

from discovery_radio.config import Config
from discovery_radio.engine import Action, RadioEngine, SkipReason
from discovery_radio.music import (
    PlayerSnapshot,
    PlayerState,
    Track,
    build_library,
)


def make_engine(names=(), artists=(), **config_kwargs) -> RadioEngine:
    return RadioEngine(
        library=build_library(list(names), list(artists)),
        config=Config(**config_kwargs),
    )


def playing(name="Song", artist="Artist", pid="PID1") -> PlayerSnapshot:
    return PlayerSnapshot(
        running=True,
        state=PlayerState.PLAYING,
        track=Track(name, artist, "Album", pid, 0.0, 200.0),
    )


def paused(name="Song", artist="Artist", pid="PID1") -> PlayerSnapshot:
    return PlayerSnapshot(
        running=True,
        state=PlayerState.PAUSED,
        track=Track(name, artist, "Album", pid, 0.0, 200.0),
    )


class TestBasicDecisions:
    def test_unowned_track_is_kept(self):
        engine = make_engine(["Other"], ["Someone"])
        assert engine.on_snapshot(playing()).should_skip is False

    def test_owned_track_is_skipped(self):
        engine = make_engine(["Song"], ["Artist"])
        decision = engine.on_snapshot(playing())
        assert decision.action is Action.SKIP
        assert decision.reason is SkipReason.IN_LIBRARY

    def test_owned_track_matched_through_normalization(self):
        engine = make_engine(["Let It Be"], ["Beatles, The"])
        decision = engine.on_snapshot(
            playing("Let It Be (2011 Remaster)", "The Beatles")
        )
        assert decision.should_skip

    def test_music_not_running_is_a_no_op(self):
        engine = make_engine(["Song"], ["Artist"])
        assert engine.on_snapshot(PlayerSnapshot(running=False)).should_skip is False

    def test_no_current_track_is_a_no_op(self):
        engine = make_engine(["Song"], ["Artist"])
        snapshot = PlayerSnapshot(running=True, state=PlayerState.STOPPED, track=None)
        assert engine.on_snapshot(snapshot).should_skip is False


class TestPausedPlayback:
    """Regression: `current track` stays populated while paused, so the
    original code skipped tracks the listener deliberately paused on."""

    def test_paused_owned_track_is_not_skipped(self):
        engine = make_engine(["Song"], ["Artist"])
        assert engine.on_snapshot(paused()).should_skip is False

    def test_skips_resume_when_playback_resumes(self):
        engine = make_engine(["Song"], ["Artist"])
        engine.on_snapshot(paused())
        assert engine.on_snapshot(playing()).should_skip is True


class TestSkipOncePerTrack:
    def test_same_track_is_only_skipped_once(self):
        engine = make_engine(["Song"], ["Artist"])
        first = engine.on_snapshot(playing())
        engine.note_skip_performed(first.reason)
        assert engine.on_snapshot(playing()).should_skip is False

    def test_failed_skip_is_retried(self):
        engine = make_engine(["Song"], ["Artist"])
        engine.on_snapshot(playing())
        engine.note_skip_failed()
        assert engine.on_snapshot(playing()).should_skip is True

    def test_new_track_is_evaluated_afresh(self):
        engine = make_engine(["Song", "Second"], ["Artist", "Artist"])
        first = engine.on_snapshot(playing(pid="PID1"))
        engine.note_skip_performed(first.reason)
        assert engine.on_snapshot(playing("Second", pid="PID2")).should_skip is True


class TestOverride:
    def test_override_keeps_owned_tracks(self):
        engine = make_engine(["Song"], ["Artist"])
        engine.toggle_override()
        assert engine.on_snapshot(playing()).should_skip is False

    def test_disabling_override_resumes_skipping_current_track(self):
        engine = make_engine(["Song"], ["Artist"])
        engine.toggle_override()
        engine.on_snapshot(playing())
        engine.toggle_override()
        assert engine.on_snapshot(playing()).should_skip is True

    def test_toggle_returns_new_state(self):
        engine = make_engine()
        assert engine.toggle_override() is True
        assert engine.toggle_override() is False


class TestRejections:
    def test_rejected_track_is_skipped_on_return(self):
        engine = make_engine()
        track = Track("Song", "Artist", "Album", "PID1")
        engine.reject_current(track)
        decision = engine.on_snapshot(playing())
        assert decision.reason is SkipReason.REJECTED

    def test_rejection_survives_a_respelled_title(self):
        engine = make_engine()
        engine.reject_current(Track("Song", "Artist", "", "PID1"))
        decision = engine.on_snapshot(playing("Song (Radio Edit)", "Artist", "PID9"))
        assert decision.should_skip


class TestArtistSaturation:
    def test_saturated_artist_is_skipped(self):
        engine = make_engine(
            ["A", "B", "C"], ["Drake", "Drake", "Drake"], artist_saturation_threshold=3
        )
        decision = engine.on_snapshot(playing("New Song", "Drake"))
        assert decision.reason is SkipReason.ARTIST_SATURATED

    def test_below_threshold_is_kept(self):
        engine = make_engine(["A"], ["Drake"], artist_saturation_threshold=3)
        assert engine.on_snapshot(playing("New Song", "Drake")).should_skip is False

    def test_zero_threshold_disables_the_rule(self):
        engine = make_engine(
            ["A", "B"], ["Drake", "Drake"], artist_saturation_threshold=0
        )
        assert engine.on_snapshot(playing("New Song", "Drake")).should_skip is False

    def test_library_membership_takes_precedence_in_reporting(self):
        engine = make_engine(["Song"], ["Drake"], artist_saturation_threshold=1)
        decision = engine.on_snapshot(playing("Song", "Drake"))
        assert decision.reason is SkipReason.IN_LIBRARY


class TestRunawayGuard:
    def test_halts_after_too_many_consecutive_skips(self):
        engine = make_engine(max_consecutive_skips=3)
        engine.rejected_keys.add(Track("Song", "Artist", "", "").key)
        for index in range(3):
            decision = engine.on_snapshot(playing(pid=f"PID{index}"))
            assert decision.should_skip
            engine.note_skip_performed(decision.reason)
        assert engine.halted is True
        assert engine.on_snapshot(playing(pid="PID99")).should_skip is False

    def test_a_kept_track_resets_the_counter(self):
        engine = make_engine(["Owned"], ["Artist"], max_consecutive_skips=3)
        first = engine.on_snapshot(playing("Owned", pid="PID1"))
        engine.note_skip_performed(first.reason)
        assert engine.consecutive_skips == 1
        engine.on_snapshot(playing("Fresh", pid="PID2"))
        assert engine.consecutive_skips == 0

    def test_resume_clears_the_halt(self):
        engine = make_engine(["Owned"], ["Artist"], max_consecutive_skips=1)
        decision = engine.on_snapshot(playing("Owned", pid="PID1"))
        engine.note_skip_performed(decision.reason)
        assert engine.halted
        engine.resume()
        assert engine.halted is False
        assert engine.on_snapshot(playing("Owned", pid="PID1")).should_skip is True

    def test_override_clears_the_halt(self):
        engine = make_engine(["Owned"], ["Artist"], max_consecutive_skips=1)
        decision = engine.on_snapshot(playing("Owned", pid="PID1"))
        engine.note_skip_performed(decision.reason)
        engine.toggle_override()
        assert engine.halted is False


class TestSessionStats:
    def test_counts_heard_skipped_and_kept(self):
        engine = make_engine(["Owned"], ["Artist"])
        first = engine.on_snapshot(playing("Owned", pid="PID1"))
        engine.note_skip_performed(first.reason)
        engine.on_snapshot(playing("Fresh", pid="PID2"))
        engine.note_kept()
        assert engine.stats.heard == 2
        assert engine.stats.skipped == 1
        assert engine.stats.kept == 1
        assert engine.stats.surfaced == 1

    def test_repeated_polls_of_one_track_count_once(self):
        engine = make_engine()
        for _ in range(5):
            engine.on_snapshot(playing(pid="PID1"))
        assert engine.stats.heard == 1
