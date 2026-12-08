"""HTTP byte ranges for Direct Play (groundwork for M7)."""

from __future__ import annotations

import pytest

from framehall.media import ByteRange, RangeNotSatisfiableError, if_range_matches, parse_range

SIZE = 10_000


@pytest.mark.parametrize(
    ("header", "start", "end"),
    [
        ("bytes=0-499", 0, 499),
        ("bytes=500-999", 500, 999),
        ("bytes=9500-", 9500, 9999),
        ("bytes=-500", 9500, 9999),
        ("bytes=0-0", 0, 0),
        ("bytes=9999-9999", 9999, 9999),
        # The end is clipped to the file, a too long suffix to its start.
        ("bytes=9000-20000", 9000, 9999),
        ("bytes=-20000", 0, 9999),
        # Unit names are case-insensitive; spaces around the specifier are allowed.
        ("Bytes= 100-199 ", 100, 199),
    ],
)
def test_single_ranges(header: str, start: int, end: int) -> None:
    byte_range = parse_range(header, SIZE)
    assert byte_range == ByteRange(start=start, end=end, size=SIZE)
    assert byte_range.length == end - start + 1
    assert byte_range.content_range == f"bytes {start}-{end}/{SIZE}"


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "items=0-10",
        "bytes",
        "bytes=",
        "bytes=-",
        "bytes=abc-def",
        "bytes=10-5",  # last before first: invalid, so ignored
        "bytes=0-1,5-9",  # several ranges: the whole file instead
        "bytes=1e3-",
        "bytes=0x10-",
        "bytes=" + "9" * 19 + "-",
        "bytes=0-" + "1," * 600,
    ],
)
def test_headers_that_mean_the_whole_file(header: str | None) -> None:
    assert parse_range(header, SIZE) is None


@pytest.mark.parametrize(
    ("header", "size"),
    [("bytes=10000-", SIZE), ("bytes=20000-20010", SIZE), ("bytes=-0", SIZE), ("bytes=0-", 0)],
)
def test_unsatisfiable_ranges(header: str, size: int) -> None:
    with pytest.raises(RangeNotSatisfiableError) as caught:
        parse_range(header, size)
    assert caught.value.code == "media_range_not_satisfiable"
    assert caught.value.size == size


def test_negative_size_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="negative"):
        parse_range("bytes=0-1", -1)


def test_if_range() -> None:
    etag = '"5f3a-1b2c"'
    modified = "Tue, 08 Dec 2026 01:00:00 GMT"
    assert if_range_matches(None, etag=etag, last_modified=modified)
    assert if_range_matches(etag, etag=etag, last_modified=modified)
    assert if_range_matches(modified, etag=etag, last_modified=modified)
    # Changed file, weak validators and unknown validators: send the whole file.
    assert not if_range_matches('"other"', etag=etag, last_modified=modified)
    assert not if_range_matches("Wed, 09 Dec 2026 01:00:00 GMT", etag=etag, last_modified=modified)
    assert not if_range_matches('W/"5f3a-1b2c"', etag='W/"5f3a-1b2c"', last_modified=modified)
    assert not if_range_matches(etag, etag=None, last_modified=None)
    assert not if_range_matches(modified, etag=etag, last_modified=None)
