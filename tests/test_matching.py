# Copyright Ryan O'Connor 2026

"""Tests for track identity normalization.

These are the highest-value tests in the project: every case here is either a
track the radio would wrongly skip or one it would wrongly keep.
"""

from __future__ import annotations

import pytest

from discovery_radio.matching import (
    build_track_key,
    normalize_artist,
    normalize_persistent_id,
    normalize_text,
    normalize_title,
    strip_edition_markers,
    strip_featured_artists,
)


class TestNormalizeText:
    def test_collapses_whitespace_and_case(self):
        assert normalize_text("  Hello   WORLD  ") == "hello world"

    def test_drops_apostrophes_so_contractions_match(self):
        assert normalize_text("Don't Stop") == normalize_text("Dont Stop")
        assert normalize_text("Rock 'n' Roll") == "rock n roll"

    def test_folds_accents(self):
        assert normalize_text("Björk") == "bjork"
        assert normalize_text("Beyoncé") == "beyonce"
        assert normalize_text("Sigur Rós") == "sigur ros"

    def test_folds_typographic_punctuation(self):
        assert normalize_text("Don’t") == normalize_text("Don't")

    def test_reduces_punctuation_to_spaces(self):
        assert normalize_text("Hello, World!") == "hello world"
        assert normalize_text("A.M./P.M.") == "a m p m"

    def test_empty_input(self):
        assert normalize_text("") == ""
        assert normalize_text("   ") == ""
        assert normalize_text("!!!") == ""

    @pytest.mark.parametrize(
        "left,right",
        [
            ("トーキョーレギー", "憧れのセーシェル諸島"),
            ("Москва", "Ленинград"),
            ("Ελλάδα", "Αθήνα"),
        ],
    )
    def test_non_latin_titles_stay_distinct(self, left, right):
        """Regression: an ASCII-only filter erased these to the same empty key."""
        assert normalize_text(left) != normalize_text(right)
        assert normalize_text(left) != ""

    def test_non_latin_titles_still_normalize(self):
        assert normalize_text("  Москва  ") == normalize_text("Москва")


class TestStripFeaturedArtists:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Jukebox Joints (feat. Joe Fox)", "Jukebox Joints"),
            ("Jukebox Joints [feat. Joe Fox]", "Jukebox Joints"),
            ("Song (featuring Someone)", "Song"),
            ("Song (ft. Someone)", "Song"),
            ("Song (with Someone)", "Song"),
            ("Song (w/ Someone)", "Song"),
            ("Song - feat. Someone", "Song"),
            ("Artist feat. Other", "Artist"),
        ],
    )
    def test_strips_credits(self, raw, expected):
        assert strip_featured_artists(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "Come with Me",
            "Sleeping with Sirens",
            "Dancing with Myself",
            "Sympathy for the Devil",
        ],
    )
    def test_preserves_ordinary_english_with(self, raw):
        """Unbracketed `with` is prose, not a credit marker."""
        assert strip_featured_artists(raw) == raw


class TestStripEditionMarkers:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Let It Be (Remastered)", "Let It Be"),
            ("Let It Be (2011 Remaster)", "Let It Be"),
            ("Let It Be - 2011 Remaster", "Let It Be"),
            ("Come Together (Deluxe Edition)", "Come Together"),
            ("Song (Bonus Track)", "Song"),
            ("Song (Album Version)", "Song"),
            ("Song (Radio Edit)", "Song"),
            ("Song (Mono)", "Song"),
            ("Song (Explicit)", "Song"),
            ("Song (Expanded)", "Song"),
            ("Song (Bonus Track) (2011 Remaster)", "Song"),
        ],
    )
    def test_strips_reissue_markers(self, raw, expected):
        assert strip_edition_markers(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "Song (Live)",
            "Song (Live at Wembley)",
            "Song (Acoustic)",
            "Song (Radiohead Remix)",
            "Song (Demo)",
            "Song (Instrumental)",
            "Song (Unplugged)",
        ],
    )
    def test_preserves_distinct_recordings(self, raw):
        """A live or remixed take is a different recording, so it stays."""
        assert strip_edition_markers(raw) == raw

    def test_mixed_group_is_preserved(self):
        """When a group carries both, keep it: a false skip is the worse error."""
        raw = "Song (Live at Wembley - 2011 Remaster)"
        assert strip_edition_markers(raw) == raw

    def test_does_not_eat_dashed_titles(self):
        assert strip_edition_markers("Six - Eight - Ten") == "Six - Eight - Ten"


class TestNormalizeArtist:
    def test_leading_article_is_dropped(self):
        assert normalize_artist("The Beatles") == normalize_artist("Beatles")

    def test_trailing_article_is_dropped(self):
        assert normalize_artist("Beatles, The") == normalize_artist("The Beatles")

    def test_ampersand_matches_and(self):
        assert normalize_artist("Hall & Oates") == normalize_artist("Hall and Oates")

    def test_ampersand_group_is_not_split(self):
        """`&` joins a duo's name; it must not be read as a credit marker."""
        assert normalize_artist("Hall & Oates") == "hall and oates"

    def test_featured_credit_is_dropped(self):
        assert normalize_artist("Drake feat. Rihanna") == normalize_artist("Drake")


class TestNormalizeTitle:
    def test_combines_feature_and_edition_stripping(self):
        assert normalize_title(
            "Everyday (feat. Rod Stewart) - 2015 Remaster"
        ) == normalize_title("Everyday")

    def test_real_library_titles(self):
        """Sampled from an actual Music library."""
        assert normalize_title(
            "Dreams, Fairytales, Fantasies (feat. Brent Faiyaz & Salaam Remi)"
        ) == normalize_title("Dreams, Fairytales, Fantasies")


class TestBuildTrackKey:
    def test_catalog_and_library_spellings_agree(self):
        catalog = build_track_key("Let It Be (2011 Remaster)", "The Beatles")
        library = build_track_key("Let It Be", "Beatles, The")
        assert catalog == library

    def test_different_songs_stay_distinct(self):
        assert build_track_key("Yesterday", "The Beatles") != build_track_key(
            "Help!", "The Beatles"
        )

    def test_same_title_different_artist_stays_distinct(self):
        assert build_track_key("Crazy", "Gnarls Barkley") != build_track_key(
            "Crazy", "Patsy Cline"
        )

    def test_live_version_is_a_separate_track(self):
        assert build_track_key("Song (Live)", "Artist") != build_track_key(
            "Song", "Artist"
        )

    def test_key_is_unambiguous_across_field_boundary(self):
        """A title must not be able to impersonate a title/artist pair."""
        assert build_track_key("A", "B C") != build_track_key("A B", "C")


class TestNormalizePersistentId:
    def test_uppercases_and_trims(self):
        assert normalize_persistent_id("  805c88b3277e62de ") == "805C88B3277E62DE"
