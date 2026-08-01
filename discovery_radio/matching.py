# Copyright Ryan O'Connor 2026

"""Track identity normalization.

The core question this module answers is "are these two strings the same song?"
Radio catalogs and personal libraries spell the same recording differently:
`Song (feat. X)` versus `Song`, `Song - 2011 Remaster` versus `Song`,
`The Beatles` versus `Beatles, The`. Every such mismatch is a track the radio
plays that the listener already owns, so recall here is the product.

The normalizers are deliberately asymmetric about what they collapse:

* Edition markers (remaster, deluxe, mono, radio edit) describe the *same*
  recording and are stripped.
* Performance markers (live, remix, acoustic, demo) describe a *different*
  recording and are preserved, so an unfamiliar live take still counts as a
  discovery.

When a bracketed group carries both, the group is kept. Skipping music the
listener wanted to hear is the worse failure.
"""

from __future__ import annotations

import re
import unicodedata

#: Separator between the fields of a composite track key. A control character
#: keeps the key unambiguous even when a title contains punctuation.
KEY_SEPARATOR = "\x00"

_EDITION_WORDS = r"""(?:
      re-?master(?:ed)?
    | deluxe
    | expanded
    | reissue
    | remastered\s+version
    | (?:\d{4}\s+)?digital\s+remaster
    | anniversary(?:\s+edition)?
    | bonus\s+track
    | album\s+version
    | single\s+version
    | radio\s+(?:edit|version)
    | original\s+(?:mix|version)
    | mono(?:\s+version)?
    | stereo(?:\s+version)?
    | explicit(?:\s+version)?
    | clean(?:\s+version)?
    | special\s+edition
    | remastered
)"""

_PRESERVE_WORDS = r"""(?:
      live
    | remix
    | acoustic
    | demo
    | instrumental
    | karaoke
    | unplugged
    | reprise
    | session
    | rework
    | edit\s+by
    | mix\s+by
    | version\s+by
    | cover
)"""

_EDITION_RE = re.compile(_EDITION_WORDS, re.IGNORECASE | re.VERBOSE)
_PRESERVE_RE = re.compile(_PRESERVE_WORDS, re.IGNORECASE | re.VERBOSE)

#: Inside brackets `with` is an unambiguous credit marker.
_FEATURE_BRACKET_MARKER = r"(?:feat\.?|ft\.?|featuring|w/|with)"
#: Unbracketed, `with` is ordinary English (`Come with Me`, `Sleeping with
#: Sirens`), so only explicit credit markers may consume the rest of a string.
_FEATURE_TRAIL_MARKER = r"(?:feat\.?|ft\.?|featuring)"

#: `Song (feat. X)`, `Song [featuring X]`.
_FEATURE_BRACKET_RE = re.compile(
    r"\s*[\(\[]\s*" + _FEATURE_BRACKET_MARKER + r"\s[^)\]]*[\)\]]",
    re.IGNORECASE,
)
#: `Song - feat. X` and trailing `Artist feat. X`.
_FEATURE_TRAIL_RE = re.compile(
    r"\s*(?:-\s*)?\b" + _FEATURE_TRAIL_MARKER + r"\s.*$",
    re.IGNORECASE,
)

#: `Song - 2011 Remaster`. Bounded so it cannot eat a title that itself
#: contains a dash before the edition marker, and brackets are excluded on both
#: sides so a dashed edition *inside* a group cannot be clipped out of it.
_EDITION_DASH_RE = re.compile(
    r"\s+-\s+[^-\(\[\)\]]*" + _EDITION_WORDS + r"[^-\(\[\)\]]*$",
    re.IGNORECASE | re.VERBOSE,
)

#: `Beatles, The` -> `The Beatles`.
_AMPERSAND_RE = re.compile(r"\s*&\s*")

_TRAILING_ARTICLE_RE = re.compile(r"^(.*),\s*(the|a|an)$", re.IGNORECASE)
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)

_BRACKET_GROUP_RE = re.compile(r"\s*[\(\[][^)\]]*[\)\]]")

#: Typographic characters that vary between catalogs but never distinguish songs.
_PUNCTUATION_MAP = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        "―": "-",
        "…": "...",
        " ": " ",
    }
)

_STRIPPABLE_PUNCTUATION_RE = re.compile(r"['’`]")


def _strip_punctuation(value: str) -> str:
    """Reduce every run of non-alphanumeric characters to a single space.

    Alphanumeric is judged per-character with `str.isalnum`, which is
    script-aware. An ASCII-only character class would erase CJK, Cyrillic, and
    Greek titles entirely, collapsing every one of them onto the empty key and
    matching them against each other.
    """

    return "".join(c if c.isalnum() else " " for c in value)


def _fold_unicode(value: str) -> str:
    """Collapse accents and typographic variants to a plain ASCII-ish form.

    `Bjork` and `Björk` are the same artist; `Dont` and `Don't` are the same
    word once the apostrophe is dropped.
    """

    value = value.translate(_PUNCTUATION_MAP)
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    return without_marks


def _is_edition_group(group: str) -> bool:
    """Report whether a bracketed group marks a reissue rather than a new take."""

    if _PRESERVE_RE.search(group):
        return False
    return bool(_EDITION_RE.search(group))


def strip_edition_markers(title: str) -> str:
    """Remove reissue and packaging markers while keeping performance variants.

    Args:
        title: Track title, already unicode-folded or raw.

    Returns:
        The title with edition-only bracketed groups and trailing dash
        editions removed. Groups that also mention a live or remix variant are
        left intact.
    """

    def replace(match: re.Match[str]) -> str:
        return "" if _is_edition_group(match.group(0)) else match.group(0)

    previous = None
    current = title
    # Repeat so `Song (Bonus Track) (2011 Remaster)` collapses fully.
    while previous != current:
        previous = current
        current = _BRACKET_GROUP_RE.sub(replace, current)
        current = _EDITION_DASH_RE.sub("", current)
    return current.strip()


def strip_featured_artists(value: str) -> str:
    """Remove `feat.` / `featuring` / `with` credits from a title or artist."""

    value = _FEATURE_BRACKET_RE.sub("", value)
    value = _FEATURE_TRAIL_RE.sub("", value)
    return value.strip()


def normalize_text(value: str) -> str:
    """Reduce arbitrary text to a comparable form.

    Folds unicode, drops apostrophes so possessives and contractions match,
    reduces every other run of non-alphanumerics to a single space, and
    casefolds.

    Args:
        value: Raw text.

    Returns:
        Normalized text, possibly empty.
    """

    value = _fold_unicode(value)
    value = _STRIPPABLE_PUNCTUATION_RE.sub("", value)
    value = value.casefold()
    value = _strip_punctuation(value)
    return " ".join(value.split())


def normalize_title(title: str) -> str:
    """Normalize a track title for identity comparison."""

    title = _fold_unicode(title)
    title = strip_featured_artists(title)
    title = strip_edition_markers(title)
    return normalize_text(title)


def normalize_artist(artist: str) -> str:
    """Normalize an artist name for identity comparison.

    Drops featured credits and leading articles so `The Beatles`,
    `Beatles, The`, and `Beatles` all agree.
    """

    artist = _fold_unicode(artist)
    artist = strip_featured_artists(artist)

    trailing = _TRAILING_ARTICLE_RE.match(artist.strip())
    if trailing:
        artist = trailing.group(1)

    artist = _LEADING_ARTICLE_RE.sub("", artist.strip())
    # `&` and `and` are interchangeable in credits. This must happen before
    # normalization, which reduces `&` to a space and would erase the
    # distinction rather than reconcile it.
    artist = _AMPERSAND_RE.sub(" and ", artist)
    return normalize_text(artist)


def build_track_key(name: str, artist: str) -> str:
    """Build the canonical identity key used for library membership tests.

    Args:
        name: Track title.
        artist: Track artist.

    Returns:
        A composite key. Two tracks sharing a key are treated as the same
        recording.
    """

    return f"{normalize_title(name)}{KEY_SEPARATOR}{normalize_artist(artist)}"


def normalize_persistent_id(persistent_id: str) -> str:
    """Normalize a Music persistent ID for stable comparison."""

    return persistent_id.strip().upper()
