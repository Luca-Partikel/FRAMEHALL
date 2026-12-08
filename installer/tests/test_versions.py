from __future__ import annotations

import pytest

from framehall_installer.detect.versions import Version


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("29.9.3", Version(29, 9, 3)),
        ("v2.26.1", Version(2, 26, 1)),
        ("Docker Compose version v5.7.1", Version(5, 7, 1)),
        ("5:29.9.3-1~debian.13~trixie", Version(29, 9, 3)),
        ("1.29.2", Version(1, 29, 2)),
        ("26.1", Version(26, 1, 0)),
        ("v2.10.2 h1:abc", Version(2, 10, 2)),
    ],
)
def test_parse(text: str, expected: Version) -> None:
    assert Version.parse(text) == expected


@pytest.mark.parametrize("text", [None, "", "unknown", "v2"])
def test_parse_without_version(text: str | None) -> None:
    assert Version.parse(text) is None


def test_ordering_and_text() -> None:
    assert Version(26, 1, 5) > Version(26, 1, 0) > Version(25, 9, 9)
    assert str(Version(2, 26)) == "2.26.0"
