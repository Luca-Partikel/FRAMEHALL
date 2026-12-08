"""Removing characters that do not belong in titles, names and descriptions.

Provider data (TMDB and TVmaze are community-edited) and ``.nfo`` files can
carry control characters and lone surrogates, which PostgreSQL cannot store
(``NUL``) or UTF-8 cannot encode, and Unicode direction overrides, which can
make a name or reason read differently from what it is (``U+202E``).
:func:`strip_unsafe` removes them. Whitespace controls (tab, line breaks) are
kept for the callers that collapse or split on them.
"""

from __future__ import annotations

import itertools
from typing import Final

_WHITESPACE_CONTROLS: Final = frozenset("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f\x85")
_REMOVED: Final = dict.fromkeys(
    code
    for code in itertools.chain(
        range(0x00, 0x20),  # C0 controls
        range(0x7F, 0xA0),  # DEL and C1 controls
        range(0x202A, 0x202F),  # embeddings and overrides
        range(0x2066, 0x206A),  # isolates
        range(0xD800, 0xE000),  # lone surrogates
    )
    if chr(code) not in _WHITESPACE_CONTROLS
)


def strip_unsafe(value: str) -> str:
    """``value`` without control characters (except whitespace), direction
    overrides and isolates, or lone surrogates."""
    return value.translate(_REMOVED)
