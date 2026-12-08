"""Track titles from the file are cleaned before clients see them (SB-2)."""

from __future__ import annotations

import pytest

from framehall.playback.service import TRACK_NAME_MAX_LENGTH, track_name


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (None, None),
        ("English (SDH)", "English (SDH)"),
        ("Deutsch \u2013 Forced", "Deutsch \u2013 Forced"),
        # Bidi overrides, isolates and marks, zero-width characters.
        ("\u202eSDH\u202c English \u2066x\u2069\u200f", "SDH English x"),
        ("Eng\u200blish\ufeff", "English"),
        # Control characters, private use, lone surrogates.
        ("a\x00b\x1bc\x7fd\x85e", "abcd e"),
        ("Kommentar\ue000\udc80", "Kommentar"),
        # White space of any kind folds to single spaces on one line.
        (" Director's\tcommentary\r\n\u2028part 2\xa0 ", "Director's commentary part 2"),
        ("", None),
        ("\u200e\u202a \t", None),
    ],
)
def test_track_names_are_shown_cleaned(title: str | None, expected: str | None) -> None:
    assert track_name(title) == expected


def test_long_track_names_are_cut() -> None:
    name = track_name("x" * 127 + " " + "y" * 900)
    assert name == "x" * 127
    assert len(track_name("z" * 1000) or "") == TRACK_NAME_MAX_LENGTH
