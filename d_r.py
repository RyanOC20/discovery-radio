#!/usr/bin/env python3

import subprocess
import time
import curses

# --- Run AppleScript ---
def run_applescript(script):
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True
    )
    return result.stdout.strip()

# --- Load library ---
def load_library():
    print("Loading library...")
    script = '''
    tell application "Music"
        set trackIDs to {}
        repeat with t in tracks of library playlist 1
            set end of trackIDs to (persistent ID of t)
        end repeat
        return trackIDs
    end tell
    '''
    output = run_applescript(script)
    ids = set(output.split(", ")) if output else set()
    print(f"Loaded {len(ids)} library tracks\n")
    return ids

# --- Get current track ---
def current_track():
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
    try:
        name, artist, pid = result.split("||")
        return name, artist, pid
    except ValueError:
        return None

# --- Skip track ---
def skip_track():
    run_applescript('tell application "Music" to next track')

# --- Main curses loop ---
def main_curses(stdscr):
    global override, quit_program
    library_ids = load_library()
    last_track_id = None
    last_override = False
    playback_started = False
    now_playing = "Awaiting playback..."  # placeholder

    override = False
    quit_program = False

    # Curses setup
    curses.curs_set(0)  # hide cursor
    stdscr.nodelay(True)  # non-blocking input
    stdscr.clear()

    while not quit_program:
        redraw_needed = False

        # --- Handle key presses ---
        try:
            key = stdscr.getch()
            if key != -1:
                if key == 15:  # Ctrl+O
                    override = not override
                    redraw_needed = True
                elif key == 17:  # Ctrl+Q
                    quit_program = True
                    break
        except:
            pass

        # --- Check current track ---
        track = current_track()
        if track:
            name, artist, pid = track
            now_playing_candidate = f"Now playing: {name} — {artist}"

            if pid != last_track_id:
                if not override and pid in library_ids:
                    skip_track()
                last_track_id = pid
                now_playing = now_playing_candidate
                playback_started = True
                redraw_needed = True

        # --- Redraw if needed ---
        if redraw_needed or not playback_started:
            stdscr.clear()
            height, width = stdscr.getmaxyx()

            # Center Now Playing
            stdscr.addstr(height // 2, max(0, (width - len(now_playing)) // 2), now_playing)

            # Override status top-right
            override_text = f"Override: {'On' if override else 'Off'}"
            stdscr.addstr(0, max(0, width - len(override_text)), override_text)

            # Bottom controls
            controls = "Toggle Override        ^o                                                      Quit        ^q"
            stdscr.addstr(height - 1, max(0, (width - len(controls)) // 2), controls)

            stdscr.refresh()

        time.sleep(0.2)  # small delay for CPU breathing

    # Clean exit
    stdscr.clear()
    curses.curs_set(1)  # restore cursor
    stdscr.refresh()
    print("Exiting discovery radio.\n")


if __name__ == "__main__":
    import curses
    curses.wrapper(main_curses)