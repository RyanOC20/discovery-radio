# Copyright Ryan O'Connor 2026

"""Tests for playback sources.

The notification parsing is covered directly; the ObjC observer itself is not
constructed here, since it needs a live Music app and a run loop.
"""

from __future__ import annotations

from discovery_radio.events import (
    PollingSource,
    create_source,
    persistent_id_from_notification,
    snapshot_from_notification,
)
from discovery_radio.music import AppleScriptError, PlayerSnapshot, PlayerState, Track


class FakeController:
    def __init__(self, snapshots=(), error=None):
        self.snapshots = list(snapshots)
        self.error = error
        self.calls = 0

    def snapshot(self):
        self.calls += 1
        if self.error:
            raise self.error
        if not self.snapshots:
            return PlayerSnapshot(running=False)
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]


def playing(pid="PID1", position=0.0):
    return PlayerSnapshot(
        running=True,
        state=PlayerState.PLAYING,
        track=Track("Song", "Artist", "Album", pid, position, 200.0),
    )


class TestPersistentIdConversion:
    def test_positive_id_matches_applescript_hex(self):
        """Observed live: AppleScript reported 16BFAD6D3FAD8C16 for this track."""
        assert persistent_id_from_notification(1639219474117528598) == "16BFAD6D3FAD8C16"

    def test_negative_id_is_reinterpreted_not_signed(self):
        """Music publishes the ID signed; AppleScript reports it unsigned.

        Both values below were captured from the same track: the integer from
        a live notification, the hex from `persistent ID` via AppleScript.
        """
        result = persistent_id_from_notification(-1771500950081160262)
        assert result == "E76A5D458F253BBA"
        assert "-" not in result

    def test_zero(self):
        assert persistent_id_from_notification(0) == "0000000000000000"

    def test_non_integer_is_empty(self):
        assert persistent_id_from_notification(None) == ""
        assert persistent_id_from_notification("not a number") == ""

    def test_always_sixteen_uppercase_hex_digits(self):
        for value in (1, -1, 2**63 - 1, -(2**63)):
            result = persistent_id_from_notification(value)
            assert len(result) == 16
            assert result == result.upper()


class TestSnapshotFromNotification:
    def test_parses_a_real_payload(self):
        """Payload shape captured from a live com.apple.Music.playerInfo."""
        info = {
            "Album": "Sundress - Single",
            "Artist": "A$AP Rocky",
            "Name": "Sundress",
            "PersistentID": 1639219474117528598,
            "Player State": "Playing",
            "Total Time": 158205,
        }
        snapshot = snapshot_from_notification(info)
        assert snapshot.running is True
        assert snapshot.state is PlayerState.PLAYING
        assert snapshot.track.name == "Sundress"
        assert snapshot.track.album == "Sundress - Single"
        assert snapshot.track.persistent_id == "16BFAD6D3FAD8C16"
        # Total Time is milliseconds; 158205 ms is 2:38.
        assert snapshot.track.duration == 158.205

    def test_paused_payload(self):
        info = {"Name": "S", "Player State": "Paused", "Total Time": 1000}
        snapshot = snapshot_from_notification(info)
        assert snapshot.state is PlayerState.PAUSED
        assert snapshot.is_playing_a_track is False

    def test_payload_without_a_track(self):
        snapshot = snapshot_from_notification({"Player State": "Stopped"})
        assert snapshot.running is True
        assert snapshot.track is None

    def test_empty_payload(self):
        assert snapshot_from_notification({}) is None

    def test_missing_duration_defaults_to_zero(self):
        snapshot = snapshot_from_notification({"Name": "S", "Player State": "Playing"})
        assert snapshot.track.duration == 0.0

    def test_unparsable_duration_defaults_to_zero(self):
        info = {"Name": "S", "Player State": "Playing", "Total Time": "soon"}
        assert snapshot_from_notification(info).track.duration == 0.0


class TestPollingSource:
    def test_first_read_hits_the_controller(self):
        controller = FakeController([playing()])
        source = PollingSource(controller, 10.0)
        assert source.snapshot().track.persistent_id == "PID1"
        assert controller.calls == 1

    def test_subsequent_reads_are_cached(self):
        """The run loop calls snapshot() every tick; it must not poll every tick."""
        controller = FakeController([playing()])
        source = PollingSource(controller, 10.0)
        for _ in range(50):
            source.snapshot()
        assert controller.calls == 1

    def test_refresh_soon_forces_a_reread(self):
        controller = FakeController([playing()])
        source = PollingSource(controller, 10.0)
        source.snapshot()
        source.refresh_soon()
        source.snapshot()
        assert controller.calls == 2

    def test_error_is_captured_not_raised(self):
        source = PollingSource(FakeController(error=AppleScriptError("boom")), 10.0)
        source.snapshot()
        error = source.take_error()
        assert isinstance(error, AppleScriptError)
        assert source.take_error() is None, "error must clear once taken"

    def test_error_keeps_the_last_good_snapshot(self):
        controller = FakeController([playing()])
        source = PollingSource(controller, 0.0)
        source.snapshot()
        controller.error = AppleScriptError("boom")
        assert source.snapshot().track.persistent_id == "PID1"

    def test_pump_and_close_are_no_ops(self):
        source = PollingSource(FakeController(), 1.0)
        source.pump()
        source.close()

    def test_wait_sleeps_without_polling(self):
        controller = FakeController([playing()])
        source = PollingSource(controller, 10.0)
        source.snapshot()
        before = controller.calls
        source.wait(0.01)
        assert controller.calls == before

    def test_description(self):
        assert PollingSource(FakeController(), 1.0).description == "polling"


class TestCreateSource:
    def test_falls_back_to_polling_when_notifications_declined(self):
        source = create_source(FakeController(), 0.25, prefer_notifications=False)
        assert source.description == "polling"

    def test_returns_a_usable_source_either_way(self):
        source = create_source(FakeController(), 0.25)
        assert source.description in {"polling", "notifications"}
        source.close()

    def test_every_backend_satisfies_the_protocol(self):
        """The run loop calls all of these, so a missing one is a crash."""
        source = create_source(FakeController(), 0.25)
        for method in ("snapshot", "pump", "wait", "take_error", "refresh_soon", "close"):
            assert callable(getattr(source, method)), method
        assert isinstance(source.description, str)
        source.close()
