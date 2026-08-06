# Discovery Radio

A terminal player companion for the macOS Music app that plays only music you
do not already own. Start any radio station or playlist, and Discovery Radio
skips every track that is already in your library, so what reaches you is new.

```
                        DISCOVERY RADIO
                    1,811 tracks in library



                          Now playing
                       Dreams, Fairytales
                           A$AP Ferg
                          Floor Seats

           0:29  ──────●───────────────────────  3:32

                  Skipped: already in your library


              heard 42   ·   kept 3   ·   skipped 30
                         Override  OFF
              o override   k keep   x reject   q quit
```

## Requirements

macOS with the Music app, and Python 3.9 or newer. No third-party
dependencies.

Optionally, `pip install 'discovery-radio[fast]'` adds PyObjC, which lets the
app react to track changes the instant they happen instead of at the next
poll. See [Backends](#backends). Without it everything still works.

## Installing

The recommended way is [pipx](https://pipx.pypa.io), which installs Discovery
Radio into its own isolated environment and puts its commands on your global
`PATH`, so they run from anywhere without touching your system Python.

```sh
brew install pipx
pipx ensurepath        # one time; adds pipx's bin directory to PATH

# from the repo root:
pipx install '.[fast]'
```

That installs two equivalent global commands:

| Command | |
| --- | --- |
| `d_r` | Short name. |
| `discovery-radio` | Long name, identical behaviour. |

The `[fast]` extra pulls in PyObjC for the instant-notification backend. Drop it
for a polling-only install with no third-party dependencies:

```sh
pipx install .
```

Start playback in Music (a station, a playlist, anything), then run `d_r`
alongside it.

### Updating

After pulling new commits, refresh the global install:

```sh
pipx install --force '.[fast]'
```

To have edits to the source take effect immediately without reinstalling,
install in editable mode instead: `pipx install --editable '.[fast]'`.

### Running without installing

The repo root ships a launcher, so you can run it straight from a clone with no
install step:

```sh
python3 d_r.py
```

## Keys

| Key | Action |
| --- | --- |
| `o` | Toggle override. While on, nothing is skipped. |
| `k` | Keep the current track: files it into your discoveries playlist. |
| `x` | Reject the current track: skips it and never surfaces it again. |
| `r` | Resume skipping after the runaway guard has paused it. |
| `q` | Quit. |

## How tracks are matched

A radio catalog and a personal library spell the same recording differently, so
a literal title comparison misses a large share of the tracks you actually own.
Titles and artists are normalized before comparison:

* Featured credits are dropped: `Purity (feat. Frank Ocean)` matches `Purity`.
* Reissue and packaging markers are dropped: `Let It Be - 2011 Remaster`,
  `(Deluxe Edition)`, `(Radio Edit)`, `(Mono)` all match the plain title.
* Leading articles and `&` are reconciled: `Beatles, The`, `The Beatles`, and
  `Hall and Oates` versus `Hall & Oates`.
* Accents, curly quotes, and punctuation are folded: `Björk` matches `Bjork`,
  `Don't` matches `Dont`.

Performance variants are deliberately **not** collapsed. A live take, remix,
acoustic version, or demo is a different recording, so it still counts as a
discovery even when you own the studio original. Skipping something you wanted
to hear is the worse failure, so where a marker is ambiguous the track is kept.

## Configuration

Optional, at `~/.config/discovery-radio/config.json`. Set
`DISCOVERY_RADIO_HOME` to relocate it.

| Key | Default | Meaning |
| --- | --- | --- |
| `poll_interval_seconds` | `0.25` | Delay between Music polls. |
| `playlist_name` | `Discovery Radio` | Where `k` files kept tracks. |
| `artist_saturation_threshold` | `0` | Skip artists you already own at least this many tracks by. `0` disables. |
| `max_consecutive_skips` | `25` | Runaway guard; see below. |
| `remember_rejections` | `true` | Persist `x` rejections across sessions. |

Rejected tracks are stored at `~/.config/discovery-radio/rejected.json`.

## Backends

How the app learns that the track changed decides how quickly it can skip.

**Polling** is the default and needs nothing extra. It asks Music on a timer,
so a skip lands somewhere within the poll interval plus the ~240 ms an Apple
Event costs.

**Notifications** is used automatically when PyObjC is installed. Music posts
a `com.apple.Music.playerInfo` distributed notification on every play, pause,
and track change, carrying name, artist, album, persistent ID, player state,
and duration. The app observes it and reacts immediately, keeping only a slow
heartbeat poll for elapsed position and for noticing when Music quits.

Measured on a live Music app, triggering a track change and timing how long
until the app saw it:

| Backend | Track change seen after | Apple Events per 5s |
| --- | --- | --- |
| Polling | 752 ms | 10 |
| Notifications | **169 ms** | **1** |

Selection is automatic and falls back silently, so the optional package is
never required.

## Behaviour worth knowing

**Pausing works.** Music keeps reporting a `current track` while paused, so
skip decisions are gated on the player actually being active. You can pause on
a track you own without it being skipped out from under you.

**Music is never launched for you.** The app checks whether Music is running
before talking to it, so starting Discovery Radio will not take over your
machine.

**The runaway guard.** If a station serves a long run of music you already own,
the app stops skipping after `max_consecutive_skips` in a row and asks you to
press `r`. This is what keeps a station made entirely of owned music from
hammering Music indefinitely.

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

The code is split so that the parts worth testing do not need a terminal or
the Music app:

| Module | Responsibility |
| --- | --- |
| `discovery_radio/matching.py` | Title and artist normalization. |
| `discovery_radio/music.py` | AppleScript bridge and parsing. |
| `discovery_radio/events.py` | Playback backends (polling, notifications). |
| `discovery_radio/engine.py` | Skip decisions and session state. |
| `discovery_radio/ui.py` | Curses rendering and layout. |
| `discovery_radio/app.py` | The run loop. |

### A note on AppleScript performance

Every call into Music is an Apple Event, and the shape of the query dominates
how the app feels. Reading the library with a `repeat with t in tracks` loop
costs one event per track per property; reading it with
`name of every track` costs one event total. On a 1,814 track library that is
the difference between **60.6 seconds** and **0.13 seconds**, so all bulk reads
go through the column form.

## License

MIT. See `LICENSE`.
