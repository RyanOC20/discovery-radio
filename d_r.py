#!/usr/bin/env python3

import subprocess
import time
import sys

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

# --- Print current track line ---
def print_now_playing(now_playing):
    sys.stdout.write("\r" + " " * 80 + "\r")  # clear line
    sys.stdout.write(f"Now playing: {now_playing}")
    sys.stdout.flush()

# --- Main loop ---
def main():
    library_ids = load_library()
    last_track_id = None

    print("Awaiting playback...\n")

    while True:
        track = current_track()
        if track:
            name, artist, pid = track
            now_playing = f"{name} — {artist}"
            
            if pid != last_track_id:
                # Track just changed
                if pid in library_ids:
                    skip_track()  # skip library track instantly
                last_track_id = pid

                # Update terminal line
                print_now_playing(now_playing)

        time.sleep(0.2)  # fast polling for instant skip

if __name__ == "__main__":
    main()