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

## Running

```sh
python3 d_r.py
```

Or install it and use the console script:

```sh
pip install -e .
discovery-radio
```

Start playback in Music (a station, a playlist, anything), and leave Discovery
Radio running alongside it.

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
