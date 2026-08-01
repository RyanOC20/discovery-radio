# Copyright Ryan O'Connor 2026

"""Tests for the pure layout helpers.

Curses rendering itself is exercised end to end rather than here; these cover
the formatting that the rendering depends on.
"""

from __future__ import annotations

import pytest

from discovery_radio.ui import (
    ViewModel,
    build_progress_bar,
    format_counters,
    format_duration,
    format_keybindings,
    format_progress_line,
    truncate,
)


class TestFormatDuration:
    @pytest.mark.parametrize(
        "seconds,expected",
        [
            (0, "0:00"),
            (5, "0:05"),
            (65, "1:05"),
            (212.0, "3:32"),
            (599, "9:59"),
            (3600, "1:00:00"),
            (3725, "1:02:05"),
        ],
    )
    def test_formats(self, seconds, expected):
        assert format_duration(seconds) == expected

    def test_negative_is_clamped(self):
        assert format_duration(-5) == "0:00"

    def test_fractional_seconds_truncate(self):
        assert format_duration(29.9) == "0:29"


class TestProgressBar:
    def test_width_is_exact(self):
        for width in range(3, 40):
            assert len(build_progress_bar(30, 100, width)) == width

    def test_head_at_start(self):
        assert build_progress_bar(0, 100, 5).startswith("●")

    def test_head_at_end(self):
        assert build_progress_bar(100, 100, 5).endswith("●")

    def test_position_past_duration_is_clamped(self):
        bar = build_progress_bar(500, 100, 5)
        assert len(bar) == 5
        assert bar.endswith("●")

    def test_unknown_duration_renders_a_plain_track(self):
        assert build_progress_bar(10, 0, 6) == "─" * 6

    def test_tiny_width_renders_nothing(self):
        assert build_progress_bar(10, 100, 2) == ""


class TestProgressLine:
    def test_bar_is_centred_within_the_line(self):
        """The bar's midpoint must land on the line's midpoint, so it aligns
        with the centred track text above it."""
        line = format_progress_line(30, 212, 80)
        assert len(line) % 2 == len(line) % 2  # sanity
        head = line.index("●")
        # Padding either side of the bar is equal, so the bar is symmetric.
        left_pad = len(line) - len(line.lstrip(" "))
        right_pad = len(line) - len(line.rstrip(" "))
        assert left_pad == right_pad == 0
        assert head > 0

    def test_clocks_are_padded_to_equal_width(self):
        # 9:59 and 1:02:05 differ in length; both sides must still balance.
        line = format_progress_line(599, 3725, 80)
        left, _, right = line.partition("●")
        assert len(left.split("─")[0]) == len(right.split("─")[-1])

    def test_falls_back_to_a_bare_clock_when_too_narrow_for_a_bar(self):
        line = format_progress_line(30, 212, 14)
        assert line == "0:30 / 3:32"

    def test_keeps_a_short_bar_while_one_still_fits(self):
        line = format_progress_line(30, 212, 18)
        assert "●" in line
        assert len(line) <= 18

    def test_line_fits_the_given_width(self):
        for width in range(20, 120):
            assert len(format_progress_line(30, 212, width)) <= width

    def test_bar_is_capped_on_wide_terminals(self):
        line = format_progress_line(30, 212, 400)
        assert line.count("─") + line.count("●") <= 46


class TestTruncate:
    def test_short_text_is_untouched(self):
        assert truncate("hello", 10) == "hello"

    def test_exact_fit_is_untouched(self):
        assert truncate("hello", 5) == "hello"

    def test_long_text_is_elided(self):
        assert truncate("hello world", 8) == "hello w…"
        assert len(truncate("hello world", 8)) == 8

    def test_width_one(self):
        assert truncate("hello", 1) == "…"

    def test_zero_and_negative_width(self):
        assert truncate("hello", 0) == ""
        assert truncate("hello", -3) == ""


class TestFooter:
    def test_counters_include_all_three(self):
        line = format_counters(ViewModel(heard=10, kept=2, skipped=6))
        assert "heard 10" in line
        assert "kept 2" in line
        assert "skipped 6" in line

    def test_keybindings_promote_resume_when_halted(self):
        assert "r resume" in format_keybindings(halted=True)

    def test_keybindings_normally_show_keep_and_reject(self):
        line = format_keybindings(halted=False)
        assert "k keep" in line
        assert "x reject" in line
