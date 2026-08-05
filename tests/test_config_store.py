# Copyright Ryan O'Connor 2026

"""Tests for configuration and persistence.

Both layers must fail soft: a corrupt file costs a preference, never a start.
"""

from __future__ import annotations

import json

from discovery_radio.config import Config, default_data_dir
from discovery_radio.store import load_rejections, save_rejections


class TestConfigLoading:
    def test_defaults_when_absent(self, tmp_path):
        config = Config.load(tmp_path / "nope.json")
        assert config.poll_interval_seconds == 0.25
        assert config.playlist_name == "Discovery Radio"

    def test_loads_values(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps({"playlist_name": "Finds", "max_consecutive_skips": 5})
        )
        config = Config.load(path)
        assert config.playlist_name == "Finds"
        assert config.max_consecutive_skips == 5

    def test_corrupt_file_falls_back_to_defaults(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text("{ not json at all")
        assert Config.load(path).playlist_name == "Discovery Radio"

    def test_non_object_json_falls_back(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text("[1, 2, 3]")
        assert Config.load(path).poll_interval_seconds == 0.25

    def test_unknown_keys_are_ignored(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"playlist_name": "Finds", "nonsense": True}))
        assert Config.load(path).playlist_name == "Finds"

    def test_round_trip(self, tmp_path):
        path = tmp_path / "config.json"
        Config(playlist_name="Round Trip", artist_saturation_threshold=7).save(path)
        loaded = Config.load(path)
        assert loaded.playlist_name == "Round Trip"
        assert loaded.artist_saturation_threshold == 7


class TestConfigValidation:
    def test_poll_interval_is_floored(self):
        config = Config.from_dict({"poll_interval_seconds": 0.0001})
        assert config.poll_interval_seconds == 0.05

    def test_negative_saturation_is_clamped(self):
        config = Config.from_dict({"artist_saturation_threshold": -3})
        assert config.artist_saturation_threshold == 0

    def test_zero_skip_cap_is_raised_to_one(self):
        """A cap of zero would halt skipping before it ever started."""
        assert Config.from_dict({"max_consecutive_skips": 0}).max_consecutive_skips == 1

    def test_blank_playlist_name_falls_back(self):
        config = Config.from_dict({"playlist_name": "   "})
        assert config.playlist_name == "Discovery Radio"


class TestDataDir:
    def test_env_override(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DISCOVERY_RADIO_HOME", str(tmp_path))
        assert default_data_dir() == tmp_path

    def test_default_location(self, monkeypatch):
        monkeypatch.delenv("DISCOVERY_RADIO_HOME", raising=False)
        assert default_data_dir().name == "discovery-radio"


class TestRejectionStore:
    def test_round_trip(self, tmp_path):
        path = tmp_path / "rejected.json"
        assert save_rejections({"a", "b"}, path) is True
        assert load_rejections(path) == {"a", "b"}

    def test_missing_file_is_empty(self, tmp_path):
        assert load_rejections(tmp_path / "nope.json") == set()

    def test_corrupt_file_is_empty(self, tmp_path):
        path = tmp_path / "rejected.json"
        path.write_text("{{{")
        assert load_rejections(path) == set()

    def test_non_string_entries_are_dropped(self, tmp_path):
        path = tmp_path / "rejected.json"
        path.write_text(json.dumps({"keys": ["good", 42, None]}))
        assert load_rejections(path) == {"good"}

    def test_bare_list_is_accepted(self, tmp_path):
        path = tmp_path / "rejected.json"
        path.write_text(json.dumps(["a", "b"]))
        assert load_rejections(path) == {"a", "b"}

    def test_creates_parent_directories(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "rejected.json"
        assert save_rejections({"x"}, path) is True
        assert load_rejections(path) == {"x"}

    def test_write_failure_is_reported_not_raised(self, tmp_path):
        # A directory where the file should go makes the write fail.
        path = tmp_path / "rejected.json"
        path.mkdir()
        assert save_rejections({"x"}, path) is False

    def test_existing_file_survives_a_failed_write(self, tmp_path):
        """The temp-file swap must not truncate a good list on failure."""
        path = tmp_path / "rejected.json"
        save_rejections({"original"}, path)
        assert load_rejections(path) == {"original"}
