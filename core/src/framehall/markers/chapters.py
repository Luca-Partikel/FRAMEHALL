"""Markers from chapter names.

Many files name their chapters ("Intro", "Opening", "Previously on",
"Credits", "Vorspann", "Abspann"). Such a chapter is the most reliable
marker there is, so it wins over detected ones. Generic names ("Chapter 3",
"Kapitel 3", numbers, time stamps) say nothing and are ignored.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from framehall.markers.models import Marker, MarkerKind, MarkerSource
from framehall.media import Chapter

MAX_INTRO_CHAPTER_SECONDS: Final = 300.0
MAX_RECAP_CHAPTER_SECONDS: Final = 300.0

# Checked in this order: "Opening Credits" is an intro, "End Credits" are credits.
_PATTERNS: Final = (
    (
        MarkerKind.RECAP,
        re.compile(
            r"\b(?:recap|previously(?: on)?|rückblick|rueckblick|was bisher geschah|"
            r"zuvor bei|bisher bei|précédemment|anteriormente)\b",
            re.IGNORECASE,
        ),
    ),
    (
        MarkerKind.PREVIEW,
        re.compile(
            r"\b(?:preview|next time|next episode|coming up|vorschau|"
            r"nächste folge|naechste folge|nächstes mal|prochainement)\b",
            re.IGNORECASE,
        ),
    ),
    (
        MarkerKind.INTRO,
        re.compile(
            r"\b(?:intro|introduction|opening (?:credits|titles|theme|song)|vorspann|"
            r"titelsequenz|title sequence|main titles?|générique(?! de fin)|theme song)\b",
            re.IGNORECASE,
        ),
    ),
    (
        MarkerKind.CREDITS,
        re.compile(
            r"\b(?:credits|end credit|outro|abspann|ending (?:credits|theme|song)|"
            r"générique de fin)\b",
            re.IGNORECASE,
        ),
    ),
)
# Words that name a marker only as the whole title ("Opening", "Ending",
# anime "OP", "ED2"); inside a longer title they mean something else.
_WHOLE_TITLES: Final = re.compile(r"(op|opening|ed|ending)\s*\d{0,2}", re.IGNORECASE)
_LIMITS: Final = {
    MarkerKind.INTRO: MAX_INTRO_CHAPTER_SECONDS,
    MarkerKind.RECAP: MAX_RECAP_CHAPTER_SECONDS,
}


def classify_chapter(title: str | None) -> MarkerKind | None:
    """The marker kind a chapter title names, or ``None``."""
    if not title:
        return None
    text = " ".join(title.split())[:100]
    if (whole := _WHOLE_TITLES.fullmatch(text)) is not None:
        return MarkerKind.INTRO if whole.group(1).lower().startswith("op") else MarkerKind.CREDITS
    for kind, pattern in _PATTERNS:
        if pattern.search(text):
            return kind
    return None


def markers_from_chapters(
    chapters: Sequence[Chapter], duration_seconds: float | None = None
) -> tuple[Marker, ...]:
    """Markers for chapters with telling names; at most one per kind (the first)."""
    found: dict[MarkerKind, Marker] = {}
    for chapter in chapters:
        kind = classify_chapter(chapter.title)
        if kind is None or kind in found:
            continue
        start = max(0.0, chapter.start_seconds)
        end = chapter.end_seconds
        if duration_seconds is not None:
            end = min(end, duration_seconds)
        if end - start <= 0 or end - start > _LIMITS.get(kind, float("inf")):
            continue
        found[kind] = Marker(
            kind=kind,
            start_seconds=round(start, 3),
            end_seconds=round(end, 3),
            source=MarkerSource.CHAPTERS,
            confidence=1.0,
        )
    return tuple(sorted(found.values(), key=lambda marker: marker.start_seconds))
