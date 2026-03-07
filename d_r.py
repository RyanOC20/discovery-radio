#!/usr/bin/env python3

import subprocess
import time
import sys
import shutil

# --- Run AppleScript and return output ---
def run_applescript(script):
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True
    )
    return result.stdout.strip()

# --- Load library track persistent IDs ---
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

# --- Get currently playing track ---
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

# --- Print now playing centered ---
def print_centered(now_playing):
    # Get terminal size
    columns, rows = shutil.get_terminal_size(fallback=(80, 24))
    blank_lines = (rows // 2)
    
    sys.stdout.write("\033[H\033[2J")  # clear terminal and move cursor home
    sys.stdout.write("\n" * blank_lines)
    sys.stdout.write(now_playing.center(columns) + "\n")
    sys.stdout.flush()

# --- Main loop ---
def main():
    library_ids = load_library()
    last_track_id = None
    playback_started = False

    print("Awaiting playback...\n")

    while True:
        track = current_track()
        if track:
            name, artist, pid = track
            now_playing = f"Now playing: {name} — {artist}"
            
            if pid != last_track_id:
                if pid in library_ids:
                    skip_track()  # skip library track instantly
                last_track_id = pid

                if not playback_started:
                    # First track detected → clear terminal
                    playback_started = True

                # Update centered display
                print_centered(now_playing)

        time.sleep(0.2)  # fast polling for instant skip

if __name__ == "__main__":
    main()