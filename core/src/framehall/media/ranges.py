"""HTTP byte ranges for Direct Play (groundwork for the streaming endpoints, M7).

Players read the original file in pieces: they ask for the header, the index
at the end and the part they play or seek to. :func:`parse_range` reads a
``Range`` header (RFC 9110 §14) for a file of known size and returns the one
range to send with ``206 Partial Content``, ``None`` to send the whole file
with ``200``, or raises :class:`RangeNotSatisfiableError` for ``416``.

Only single ranges are served. A request for several ranges gets the whole
file, which RFC 9110 allows; it also keeps a header listing thousands of tiny
ranges from turning into thousands of reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from framehall.media.errors import RangeNotSatisfiableError

__all__ = ["ByteRange", "if_range_matches", "parse_range"]

# bytes=first-last, bytes=first-, bytes=-suffix; at most 18 digits (< 1 EB).
_SPEC = re.compile(r"(?:(\d{1,18})-(\d{0,18})|-(\d{1,18}))")
_MAX_HEADER = 1024


@dataclass(frozen=True, slots=True)
class ByteRange:
    """Bytes ``start`` to ``end`` (inclusive) of a file of ``size`` bytes."""

    start: int
    end: int
    size: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def content_range(self) -> str:
        """Value of the ``Content-Range`` header of the 206 response."""
        return f"bytes {self.start}-{self.end}/{self.size}"


def parse_range(header: str | None, size: int) -> ByteRange | None:
    """The single byte range ``header`` asks for in a file of ``size`` bytes.

    Returns ``None`` (send the whole file) for no header, another unit,
    several ranges or a malformed header. Raises
    :class:`RangeNotSatisfiableError` when the range starts at or after the
    end of the file; answer with 416 and ``Content-Range: bytes */<size>``.
    """
    if size < 0:
        msg = "the file size cannot be negative"
        raise ValueError(msg)
    if header is None or len(header) > _MAX_HEADER:
        return None
    unit, separator, specs = header.strip().partition("=")
    if not separator or unit.strip().lower() != "bytes":
        return None
    parts = [part.strip() for part in specs.split(",")]
    if len(parts) != 1:
        return None
    match = _SPEC.fullmatch(parts[0])
    if match is None:
        return None
    first, last, suffix = match.groups()

    if suffix is not None:
        length = int(suffix)
        if length == 0 or size == 0:
            raise RangeNotSatisfiableError("the requested range is empty", size=size)
        return ByteRange(start=max(size - length, 0), end=size - 1, size=size)

    start = int(first)
    if last and int(last) < start:
        return None  # invalid range-spec: ignore the header
    if start >= size:
        msg = "the requested range starts after the end of the file"
        raise RangeNotSatisfiableError(msg, size=size)
    end = min(int(last), size - 1) if last else size - 1
    return ByteRange(start=start, end=end, size=size)


def if_range_matches(if_range: str | None, *, etag: str | None, last_modified: str | None) -> bool:
    """Whether a ``Range`` request may be answered partially (RFC 9110 §13.1.5).

    ``If-Range`` carries the strong entity tag or the ``Last-Modified`` date
    the client saw. When it no longer matches, the file changed and the whole
    file is sent instead of a piece of the new one.
    """
    if if_range is None:
        return True
    value = if_range.strip()
    if value.startswith(('"', "W/")):
        # Weak tags never match (strong comparison).
        return etag is not None and not etag.startswith("W/") and value == etag
    return last_modified is not None and value == last_modified
