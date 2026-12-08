"""Which two MediathekView downloads are language versions of one broadcast.

MediathekView lists the original version of a film next to the German one,
with a suffix in the title: ``Skyfall`` and ``Skyfall (Englisch)`` on 3sat,
``… (Originalversion)`` on ARD. Titles only nominate a pair; the join
(:mod:`framehall.sources.downloads.join`) decides from the files themselves
(identical video). See ``docs/sources/LANGUAGE_VERSIONS.md``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Final

from framehall.sources.models import RemoteItem

LIST_DURATION_TOLERANCE: Final = 2
"""Seconds two film-list durations of a pair may differ."""

# Suffix (case-insensitive, without the brackets) -> language of the audio,
# if the suffix says which one.
ORIGINAL_SUFFIXES: Final[dict[str, str | None]] = {
    "englisch": "eng",
    "englische originalfassung": "eng",
    "originalversion": None,
    "originalfassung": None,
    "ov": None,
}
_SUFFIX: Final = re.compile(r"^(?P<base>.*\S)\s*\((?P<suffix>[^()]{1,40})\)$")
_SPACES: Final = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class VersionTitle:
    base: str
    """The title without the language suffix, folded for comparison."""
    original: bool
    """True for the original version (a suffix), False for the German one."""
    language: str | None = None
    """The original version's language if the suffix names it (ISO 639-2/T)."""


def _fold(text: str) -> str:
    return _SPACES.sub(" ", text).strip().casefold()


def version_title(title: str) -> VersionTitle:
    """The title's base and whether it names the original version."""
    folded = _fold(title)
    match = _SUFFIX.match(folded)
    if match is not None:
        suffix = match["suffix"].strip()
        if suffix in ORIGINAL_SUFFIXES:
            return VersionTitle(match["base"], original=True, language=ORIGINAL_SUFFIXES[suffix])
    return VersionTitle(folded, original=False)


def are_language_versions(german: RemoteItem, other: RemoteItem) -> bool:
    """Whether ``german`` is the German version and ``other`` the original
    version of one broadcast, by their film-list entries."""
    first, second = version_title(german.title), version_title(other.title)
    if first.original or not second.original or first.base != second.base:
        return False
    if german.channel is None or other.channel is None:
        return False
    if _fold(german.channel) != _fold(other.channel):
        return False
    if _fold(german.series or "") != _fold(other.series or ""):
        return False
    durations = (german.duration_seconds, other.duration_seconds)
    if durations[0] is None or durations[1] is None:
        return False
    return abs(durations[0] - durations[1]) <= LIST_DURATION_TOLERANCE


def pair_lock_key(destination_root: str, item: RemoteItem) -> int:
    """The second key (signed 32-bit) of the advisory lock on the pair
    ``item`` belongs to in ``destination_root``, the same for both versions.
    The first key is ``locks.LANGUAGE_PAIR_LOCK``: two-key locks never meet
    Core's one-key locks. Two pairs with the same hash only wait for each
    other."""
    parts = (
        destination_root,
        _fold(item.channel or ""),
        _fold(item.series or ""),
        version_title(item.title).base,
    )
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big", signed=True)
