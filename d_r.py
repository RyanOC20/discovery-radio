# Copyright Ryan O'Connor 2026

import subprocess
import time
import curses
import sys
from typing import Optional, Set, Tuple

TRACK_FIELD_SEPARATOR = "||"
POLL_INTERVAL_SECONDS = 0.2

def run_applescript(script: str) -> str:
    """Execute an AppleScript snippet via `osascript` and return stdout.

    Args:
        script: AppleScript source to execute.

    Returns:
        Stripped stdout from `osascript`. Returns an empty string when no output
        is produced or when execution fails.

    Side Effects:
        Prints a formatted error message to stderr when `osascript` exits non-zero.

    Raises:
        FileNotFoundError: If `osascript` is not available on the system.
    """

    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True
    )
    if result.returncode != 0:
        err = result.stderr.strip() or "Unknown AppleScript error"
        print(f"AppleScript error ({result.returncode}): {err}", file=sys.stderr)
    return result.stdout.strip()


def normalize_pid(pid: str) -> str:
    """Normalize a Music app persistent ID for stable comparisons.

    Args:
        pid: Raw persistent ID value.

    Returns:
        Uppercased, trimmed persistent ID.
    """

    return pid.strip().upper()


def normalize_text(value: str) -> str:
    """Normalize track metadata for case-insensitive, whitespace-tolerant matching.

    Args:
        value: Raw text value (track name or artist).

    Returns:
        Text with internal whitespace collapsed and casefolded.
    """

    return " ".join(value.split()).casefold()


def build_track_key(name: str, artist: str) -> str:
    """Build a canonical track identity key from name and artist.

    Args:
        name: Track title.
        artist: Track artist.

    Returns:
        A normalized composite key joined by `TRACK_FIELD_SEPARATOR`.
    """

    return f"{normalize_text(name)}{TRACK_FIELD_SEPARATOR}{normalize_text(artist)}"


def load_library() -> Set[str]:
    """Load Music library tracks and return normalized identity keys.

    Queries the Music app library playlist and converts each `(name, artist)` pair
    into the canonical key format used for skip decisions.

    Returns:
        Set of normalized track keys for all parsable library entries.

    Side Effects:
        Prints progress and summary messages to stdout.
    """ 
    print("Loading library...")
    script = '''
    tell application "Music"
        set trackEntries to {}
        repeat with t in tracks of library playlist 1
            set end of trackEntries to ((name of t) & "||" & (artist of t))
        end repeat
        set AppleScript's text item delimiters to linefeed
        set outputText to trackEntries as text
        set AppleScript's text item delimiters to ""
        return outputText
    end tell
    '''

    output = run_applescript(script)
    library_keys: Set[str] = set()
    if output:
        for line in output.splitlines():
            parts = line.split(TRACK_FIELD_SEPARATOR, 1)
            if len(parts) != 2:
                continue
            library_keys.add(build_track_key(parts[0], parts[1]))
    print(f"Loaded {len(library_keys)} library tracks\n")
    return library_keys


def current_track() -> Optional[Tuple[str, str, str]]:
    """Fetch the currently playing track from the Music app.

    Returns:
        `(name, artist, normalized_persistent_id)` when a current track is available
        and parsable; otherwise `None`.
    """

    script = '''
    tell application "Music"
        if not (exists current track) then return ""
        set t to current track
        return (name of t) & "||" & (artist of t) & "||" & (persistent ID of t)
    end tell
    '''
    result = run_applescript(script)
    if not result:
        return None
    parts = result.split(TRACK_FIELD_SEPARATOR, 2)
    if len(parts) != 3:
        return None
    name, artist, pid = parts
    return name, artist, normalize_pid(pid)

def skip_track() -> None:
    """Advance Music playback to the next track."""

    run_applescript(f'tell application "Music" to next track')


def handle_key_presses(stdscr, override: bool) -> Tuple[bool, bool, bool]:
    """Consume buffered keyboard input and update UI control state.

    Recognized keys:
        - `o` / `O`: Toggle override mode.
        - `q` / `Q`: Request program quit.

    Args:
        stdscr: Active curses window with non-blocking input enabled.
        override: Current override state.

    Returns:
        Tuple of:
        - updated override state,
        - quit flag,
        - redraw-needed flag.
    """

    redraw_needed = False
    quit_program = False

    while True:
        key = stdscr.getch()
        if key == -1:
            break

        if key in (ord("o"), ord("O")):
            override = not override
            redraw_needed = True
            # Avoid rapid double-toggle from buffered repeat key events.
            curses.flushinp()
        elif key in (ord("q"), ord("Q")):
            quit_program = True
            break

    return override, quit_program, redraw_needed


def draw_screen(stdscr, now_playing: str, override: bool) -> None:
    """Render the terminal UI for current playback and controls.

    Args:
        stdscr: Active curses window.
        now_playing: Status text to display.
        override: Whether override mode is enabled.

    Side Effects:
        Clears and redraws the curses window, then refreshes the screen.
    """

    stdscr.clear()
    height, width = stdscr.getmaxyx()

    def add_line(y: int, text: str) -> None:
        if y < 0 or y >= height or width <= 0:
            return
        line = text[: max(0, width - 1)]
        x = max(0, (width - len(line)) // 2) if y == height // 2 else 0
        try:
            stdscr.addstr(y, x, line)
        except curses.error:
            pass

    add_line(height // 2, now_playing)
    add_line(height - 3, f"Override           {' On' if override else 'Off'}")
    add_line(height - 2, "Toggle Override      o")
    add_line(height - 1, "Quit                 q")
    stdscr.refresh()

def main_curses(stdscr) -> None:
    """Run the discovery-radio curses event loop.

    Behavior:
        - Loads library track keys once at startup.
        - Polls current track at a fixed interval.
        - Skips tracks found in the library unless override is enabled.
        - Handles keyboard controls and redraws UI as needed.

    Args:
        stdscr: Root curses window provided by `curses.wrapper`.

    Side Effects:
        Interacts with the Music app, updates terminal UI, and prints exit message.
    """

    # Load library
    library_track_keys = load_library()

    last_track_id: Optional[str] = None
    last_skipped_pid: Optional[str] = None
    playback_started = False
    now_playing = "Awaiting playback..."
    override = False
    last_override = False
    quit_program = False

    # Curses setup
    curses.curs_set(0)  # hide cursor
    stdscr.nodelay(True)  # non-blocking input
    stdscr.clear()

    while not quit_program:
        redraw_needed = False

        # --- Handle key presses ---
        override, quit_program, input_changed = handle_key_presses(stdscr, override)
        redraw_needed = redraw_needed or input_changed
        if quit_program:
            break

        if override and not last_override:
            # Clear dedupe when entering override so skip resumes cleanly when turned off.
            last_skipped_pid = None
        last_override = override

        # --- Check current track ---
        track = current_track()
        if track:
            name, artist, pid = track
            current_track_key = build_track_key(name, artist)
            now_playing_candidate = f"Now playing: {name} — {artist}"

            # Only act on a new track
            if pid != last_track_id:
                last_track_id = pid
                last_skipped_pid = None
                now_playing = now_playing_candidate
                playback_started = True
                redraw_needed = True

            # Skip if in library AND override is OFF, once per track ID.
            if not override and current_track_key in library_track_keys and pid != last_skipped_pid:
                skip_track()
                last_skipped_pid = pid

        # --- Redraw display ---
        if redraw_needed or not playback_started:
            draw_screen(stdscr, now_playing, override)

        time.sleep(POLL_INTERVAL_SECONDS)  # small delay for CPU breathing

    # Clean exit
    stdscr.clear()
    curses.curs_set(1)  # restore cursor
    stdscr.refresh()
    print("Exiting discovery radio.\n")


if __name__ == "__main__":
    curses.wrapper(main_curses)
