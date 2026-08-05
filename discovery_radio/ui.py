# Copyright Ryan O'Connor 2026

"""Curses rendering.

The layout is anchored rather than flowed: each block sits at a fixed offset
from the vertical centre so lines do not jump as titles change length. Redraws
use `erase` rather than `clear`, since `clear` forces a full repaint and
visibly flickers at poll frequency.

Pure layout helpers live at module scope so they can be tested without a
terminal.
"""

from __future__ import annotations

import contextlib
import curses
from dataclasses import dataclass
from enum import Enum

from .engine import SkipReason

TITLE = "DISCOVERY RADIO"

#: Minimum terminal size the full layout needs.
MIN_WIDTH = 40
MIN_HEIGHT = 12


class MessageLevel(Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


@dataclass
class Message:
    """A transient line shown beneath the player."""

    text: str
    level: MessageLevel = MessageLevel.INFO


@dataclass
class ViewModel:
    """Everything the screen needs for one frame."""

    status_line: str = "Waiting for playback..."
    track_title: str = ""
    track_artist: str = ""
    track_album: str = ""
    position: float = 0.0
    duration: float = 0.0
    show_progress: bool = False

    override: bool = False
    halted: bool = False
    heard: int = 0
    surfaced: int = 0
    skipped: int = 0
    kept: int = 0

    library_size: int = 0
    message: Message | None = None
    last_skip_reason: SkipReason | None = None


def format_duration(seconds: float) -> str:
    """Format a duration as `m:ss`, or `h:mm:ss` past an hour.

    Args:
        seconds: Duration in seconds. Negative values are treated as zero.

    Returns:
        A compact clock string.
    """

    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def build_progress_bar(position: float, duration: float, width: int) -> str:
    """Render a single-line progress bar.

    Args:
        position: Elapsed seconds.
        duration: Total seconds. Non-positive durations render an empty track.
        width: Character width of the bar.

    Returns:
        A bar string of exactly `width` characters, or empty when width is
        too small to be meaningful.
    """

    if width < 3:
        return ""
    if duration <= 0:
        return "─" * width

    fraction = min(1.0, max(0.0, position / duration))
    head = int(round(fraction * (width - 1)))
    return "─" * head + "●" + "─" * (width - head - 1)


def truncate(text: str, width: int) -> str:
    """Truncate `text` to `width` columns, marking elision with an ellipsis."""

    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return "…"
    return text[: width - 1] + "…"


#: Widest the progress bar is allowed to grow, so it stays readable on a
#: full-screen terminal instead of stretching edge to edge.
MAX_BAR_WIDTH = 46


def format_progress_line(position: float, duration: float, width: int) -> str:
    """Build the elapsed / bar / total line.

    Both clocks are padded to a common width so the bar sits symmetrically
    about the centre of the line. Centering `bar + clock` as one string would
    instead push the bar off-centre relative to the track text above it.

    Args:
        position: Elapsed seconds.
        duration: Total seconds.
        width: Available terminal width.

    Returns:
        The formatted line, or a bare clock when there is no room for a bar.
    """

    elapsed = format_duration(position)
    total = format_duration(duration)
    clock_width = max(len(elapsed), len(total))
    left = elapsed.rjust(clock_width)
    right = total.ljust(clock_width)

    # Two spaces of gutter either side of the bar.
    bar_width = min(MAX_BAR_WIDTH, width - 2 * clock_width - 6)
    bar = build_progress_bar(position, duration, bar_width)
    if not bar:
        return f"{elapsed} / {total}"
    return f"{left}  {bar}  {right}"


def format_counters(view: ViewModel) -> str:
    """Build the session counter line."""

    parts = [
        f"heard {view.heard}",
        f"kept {view.kept}",
        f"skipped {view.skipped}",
    ]
    return "   ·   ".join(parts)


def format_keybindings(halted: bool) -> str:
    """Build the footer hint line, promoting resume when skipping is halted."""

    if halted:
        return "r resume   o override   q quit"
    return "o override   k keep   x reject   q quit"


class Screen:
    """Owns the curses window and paints frames."""

    def __init__(self, stdscr) -> None:
        self._stdscr = stdscr
        self._colors: dict = {}
        self._setup()

    def _setup(self) -> None:
        curses.curs_set(0)
        self._stdscr.nodelay(True)
        self._stdscr.keypad(True)
        try:
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_GREEN, -1)
            curses.init_pair(3, curses.COLOR_YELLOW, -1)
            curses.init_pair(4, curses.COLOR_RED, -1)
            self._colors = {
                "accent": curses.color_pair(1),
                MessageLevel.SUCCESS: curses.color_pair(2),
                MessageLevel.WARNING: curses.color_pair(3),
                MessageLevel.ERROR: curses.color_pair(4),
                MessageLevel.INFO: curses.A_DIM,
            }
        except curses.error:
            # Monochrome terminal. Attributes below degrade to plain text.
            self._colors = {}

    def _attr(self, key, fallback: int = curses.A_NORMAL) -> int:
        return self._colors.get(key, fallback)

    def _centered(self, y: int, text: str, attr: int = curses.A_NORMAL) -> None:
        height, width = self._stdscr.getmaxyx()
        if y < 0 or y >= height:
            return
        line = truncate(text, width - 1)
        x = max(0, (width - len(line)) // 2)
        # Writing the last cell of the window is always an error in curses.
        with contextlib.suppress(curses.error):
            self._stdscr.addstr(y, x, line, attr)

    def getch(self) -> int:
        """Read one buffered key, or -1 when the input queue is empty."""

        return self._stdscr.getch()

    def flush_input(self) -> None:
        """Discard buffered input.

        Used after a toggle so an autorepeating key cannot flip it twice.
        """

        with contextlib.suppress(curses.error):
            curses.flushinp()

    def restore(self) -> None:
        """Return the terminal to a usable state on exit.

        The screen is wiped first so quitting does not leave a dead copy of
        the player painted above the shell prompt.
        """

        with contextlib.suppress(curses.error):
            self._stdscr.erase()
            self._stdscr.refresh()
            curses.curs_set(1)
        self._stdscr.keypad(False)
        self._stdscr.nodelay(False)

    def render(self, view: ViewModel) -> None:
        """Paint one frame."""

        self._stdscr.erase()
        height, width = self._stdscr.getmaxyx()

        if height < MIN_HEIGHT or width < MIN_WIDTH:
            self._render_too_small(height, width)
            self._stdscr.refresh()
            return

        self._centered(1, TITLE, self._attr("accent", curses.A_BOLD) | curses.A_BOLD)
        if view.library_size:
            self._centered(2, f"{view.library_size:,} tracks in library", curses.A_DIM)

        centre = height // 2
        # First row owned by the footer. Optional blocks below the player are
        # only drawn when they fit above it, otherwise a short terminal
        # overlaps the progress bar and the counters on the same line.
        footer_top = height - 4

        if view.track_title:
            self._centered(centre - 2, view.status_line, curses.A_DIM)
            self._centered(centre - 1, view.track_title, curses.A_BOLD)
            self._centered(centre, view.track_artist)
            if view.track_album:
                self._centered(centre + 1, view.track_album, curses.A_DIM)
            if view.show_progress and centre + 3 < footer_top:
                self._render_progress(centre + 3, width, view)
        else:
            self._centered(centre, view.status_line, curses.A_DIM)

        if view.message and centre + 5 < footer_top:
            self._centered(
                centre + 5,
                view.message.text,
                self._attr(view.message.level, curses.A_DIM),
            )

        self._render_footer(height, view)
        self._stdscr.refresh()

    def _render_too_small(self, height: int, width: int) -> None:
        if height >= 1:
            self._centered(height // 2, truncate("Terminal too small", width - 1))

    def _render_progress(self, y: int, width: int, view: ViewModel) -> None:
        line = format_progress_line(view.position, view.duration, width)
        self._centered(y, line, curses.A_DIM)

    def _render_footer(self, height: int, view: ViewModel) -> None:
        self._centered(height - 4, format_counters(view), curses.A_DIM)

        if view.halted:
            self._centered(
                height - 3,
                "Skipping paused after too many in a row",
                self._attr(MessageLevel.WARNING, curses.A_BOLD),
            )
        else:
            state = "ON" if view.override else "OFF"
            attr = (
                self._attr(MessageLevel.WARNING, curses.A_BOLD)
                if view.override
                else curses.A_DIM
            )
            self._centered(height - 3, f"Override  {state}", attr)

        self._centered(height - 2, format_keybindings(view.halted), curses.A_DIM)
