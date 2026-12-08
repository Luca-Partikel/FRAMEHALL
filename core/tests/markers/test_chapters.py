from __future__ import annotations

import pytest

from framehall.markers import (
    Marker,
    MarkerKind,
    MarkerSource,
    classify_chapter,
    markers_from_chapters,
)
from framehall.media import Chapter


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Intro", MarkerKind.INTRO),
        ("Opening Credits", MarkerKind.INTRO),
        ("Opening Theme", MarkerKind.INTRO),
        ("Opening", MarkerKind.INTRO),
        ("OP", MarkerKind.INTRO),
        ("op 2", MarkerKind.INTRO),
        ("Vorspann", MarkerKind.INTRO),
        ("Générique", MarkerKind.INTRO),
        ("Main Title", MarkerKind.INTRO),
        ("Previously on", MarkerKind.RECAP),
        ("Recap", MarkerKind.RECAP),
        ("Was bisher geschah", MarkerKind.RECAP),
        ("Rückblick", MarkerKind.RECAP),
        ("End Credits", MarkerKind.CREDITS),
        ("Credits", MarkerKind.CREDITS),
        ("Abspann", MarkerKind.CREDITS),
        ("Ending", MarkerKind.CREDITS),
        ("ED", MarkerKind.CREDITS),
        ("Ending Theme", MarkerKind.CREDITS),
        ("Générique de fin", MarkerKind.CREDITS),
        ("Outro", MarkerKind.CREDITS),
        ("Preview", MarkerKind.PREVIEW),
        ("Next Time", MarkerKind.PREVIEW),
        ("Vorschau", MarkerKind.PREVIEW),
        ("Nächste Folge", MarkerKind.PREVIEW),
    ],
)
def test_telling_chapter_names(title: str, kind: MarkerKind) -> None:
    assert classify_chapter(title) is kind


@pytest.mark.parametrize(
    "title",
    [
        None,
        "",
        "Chapter 3",
        "Kapitel 3",
        "00:12:00.000",
        "3",
        "The Grand Opening",
        "A Happy Ending",
        "Operation",
        "Edward",
        "Introspection",
        "Credit Card",
    ],
)
def test_generic_or_misleading_names(title: str | None) -> None:
    assert classify_chapter(title) is None


def _chapter(index: int, start: float, end: float, title: str | None) -> Chapter:
    return Chapter(index=index, start_seconds=start, end_seconds=end, title=title)


def test_markers_from_chapters() -> None:
    chapters = [
        _chapter(0, 0, 45.2, "Previously on"),
        _chapter(1, 45.2, 135.0, "Opening"),
        _chapter(2, 135.0, 1300.0, "Chapter 3"),
        _chapter(3, 1300.0, 1400.0, "Opening"),
        _chapter(4, 2500.0, 2600.0, "End Credits"),
        _chapter(5, 2600.0, 2700.5, "Next Time"),
    ]
    markers = markers_from_chapters(chapters, duration_seconds=2650.0)
    assert markers == (
        Marker(
            kind=MarkerKind.RECAP,
            start_seconds=0,
            end_seconds=45.2,
            source=MarkerSource.CHAPTERS,
            confidence=1,
        ),
        Marker(
            kind=MarkerKind.INTRO,
            start_seconds=45.2,
            end_seconds=135,
            source=MarkerSource.CHAPTERS,
            confidence=1,
        ),
        Marker(
            kind=MarkerKind.CREDITS,
            start_seconds=2500,
            end_seconds=2600,
            source=MarkerSource.CHAPTERS,
            confidence=1,
        ),
        Marker(
            kind=MarkerKind.PREVIEW,
            start_seconds=2600,
            end_seconds=2650,
            source=MarkerSource.CHAPTERS,
            confidence=1,
        ),
    )


def test_implausible_chapters_are_ignored() -> None:
    chapters = [
        _chapter(0, 0, 900, "Intro"),  # 15 minutes is not an intro
        _chapter(1, 100, 100, "Credits"),
        _chapter(2, 3000, 3100, "Credits"),  # after the end of the file
    ]
    assert markers_from_chapters(chapters, duration_seconds=2000) == ()
    assert markers_from_chapters([]) == ()
