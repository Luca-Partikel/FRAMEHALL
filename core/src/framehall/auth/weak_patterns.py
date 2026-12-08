"""Patterns that make long passwords guessable (AUTH_REQUIREMENTS PW-5).

A bundled list of common passwords mostly holds short entries, so on its own
it misses what people type to pass a length rule: a common word with digits
and symbols around it (``Password1234!``), a short unit repeated
(``abcabcabcabcabc``) or a run along the alphabet or a keyboard row
(``qwertyuiop123``). The functions here take an already NFKC-normalised,
case-folded password.
"""

from __future__ import annotations

import itertools
import unicodedata

# Rows of common keyboard layouts (QWERTY, QWERTZ, AZERTY), digits included.
_KEYBOARD_ROWS = (
    "1234567890",
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "qwertzuiop",
    "yxcvbnm",
    "azertyuiop",
    "qsdfghjklm",
    "wxcvbn",
)
# A unit of up to this many characters, repeated, is a weak password.
SHORT_UNIT = 4
# Share of neighbouring character pairs that follow a sequence or a keyboard
# row from which a password counts as "mostly sequential".
SEQUENTIAL_SHARE = 0.6


def _neighbours() -> frozenset[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for row in _KEYBOARD_ROWS:
        for first, second in itertools.pairwise(row):
            pairs.add((first, second))
            pairs.add((second, first))
    return frozenset(pairs)


_KEYBOARD_NEIGHBOURS = _neighbours()


def _is_decoration(character: str) -> bool:
    category = unicodedata.category(character)
    return character.isdigit() or character.isspace() or category.startswith(("P", "S"))


def strip_decoration(password: str) -> str:
    """The password without leading and trailing digits, spaces, punctuation and symbols."""
    start, end = 0, len(password)
    while start < end and _is_decoration(password[start]):
        start += 1
    while end > start and _is_decoration(password[end - 1]):
        end -= 1
    return password[start:end]


def repeated_unit(password: str) -> str | None:
    """The shortest unit that ``password`` repeats (at least twice), or ``None``."""
    length = len(password)
    for size in range(1, length // 2 + 1):
        unit = password[:size]
        if (unit * (length // size + 1))[:length] == password:
            return unit
    return None


def _follows(first: str, second: str) -> bool:
    if (first, second) in _KEYBOARD_NEIGHBOURS:
        return True
    same_class = (first.isdigit() and second.isdigit()) or (first.isalpha() and second.isalpha())
    return same_class and abs(ord(first) - ord(second)) == 1


def sequential_share(password: str) -> float:
    """Share of neighbouring pairs that step along the alphabet, digits or a keyboard row."""
    if len(password) < 2:
        return 0.0
    steps = sum(_follows(a, b) for a, b in itertools.pairwise(password))
    return steps / (len(password) - 1)
