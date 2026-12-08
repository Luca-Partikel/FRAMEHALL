from __future__ import annotations

import pytest
from pydantic import ValidationError

from framehall.markers import Marker, MarkerKind, MarkerSource


def test_marker_fields_and_duration() -> None:
    marker = Marker(
        kind=MarkerKind.INTRO,
        start_seconds=5,
        end_seconds=65.5,
        source=MarkerSource.FINGERPRINT,
        confidence=0.75,
    )
    assert marker.duration_seconds == 60.5
    assert marker.model_dump(mode="json") == {
        "kind": "intro",
        "start_seconds": 5.0,
        "end_seconds": 65.5,
        "source": "fingerprint",
        "confidence": 0.75,
    }
    with pytest.raises(ValidationError):
        marker.start_seconds = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    ("start", "end", "confidence"),
    [
        (10, 10, 1),
        (10, 5, 1),
        (-1, 5, 1),
        (0, 5, 1.5),
        (0, 5, -0.1),
        (0, float("inf"), 1),
        (0, float("nan"), 1),
        (0, 5, float("nan")),
    ],
)
def test_invalid_markers(start: float, end: float, confidence: float) -> None:
    with pytest.raises(ValidationError):
        Marker(
            kind=MarkerKind.CREDITS,
            start_seconds=start,
            end_seconds=end,
            source=MarkerSource.MANUAL,
            confidence=confidence,
        )


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        Marker.model_validate(
            {
                "kind": "intro",
                "start_seconds": 0,
                "end_seconds": 1,
                "source": "chapters",
                "confidence": 1,
                "skip": True,
            }
        )
