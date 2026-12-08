"""Keyframe times from container indexes, without reading the media data.

Reading every packet of a file to find its keyframes takes minutes for a
large remux on a network share. Most files carry an index that already lists
them:

- **MP4/MOV**: the sync sample table (``stss``) of the video track, with the
  decoding times (``stts``), composition offsets (``ctts``) and the edit list
  (``elst``) that FFmpeg applies to them.
- **Matroska/WebM**: the ``Cues`` element, which muxers fill with every
  video keyframe.

:func:`index_keyframe_times` reads only those structures (a few hundred
kilobytes at most) and returns the times FFprobe would print, or ``None``
when the file has no usable index or uses a feature this reader does not
reproduce exactly (fragmented MP4, edit lists that cut media, several edits,
Matroska without Cues). Callers fall back to reading the packets then, and
check the index against a few packet windows before trusting it, because a
Matroska muxer may also write sparse Cues.

Every size read from the file is checked against the file and against fixed
limits before anything is allocated. Tables are kept as packed arrays (four
bytes per value) and walked run by run, and only the keyframes get a time.
Every call has one budget of box and element headers, counted over all
nesting levels, one budget of table entries, and a deadline, so a hostile
file costs bounded memory and time. Call it from a worker, never while
answering a request.
"""

from __future__ import annotations

import itertools
import os
import struct
import sys
import time
from array import array
from collections.abc import Iterator
from dataclasses import dataclass, field
from fractions import Fraction

__all__ = ["CONTAINER_INDEX_FORMATS", "index_format", "index_keyframe_times"]

CONTAINER_INDEX_FORMATS = ("mp4", "matroska")
"""Containers :func:`index_keyframe_times` reads (see :func:`index_format`)."""

# Limits: tables and elements larger than these are refused (fall back).
_MAX_TABLE_BYTES = 64 * 1024 * 1024
_MAX_HEADER_ELEMENT_BYTES = 16 * 1024 * 1024
_MAX_TOP_LEVEL = 100_000
_MAX_NESTED = 1_000_000
# 5 million samples: 23 hours at 60 frames per second.
_MAX_SAMPLES = 5_000_000
# Keyframes returned; an all-intra film of 2 hours at 60 fps has 432,000.
_MAX_KEYFRAMES = 1_000_000
# Work per call. Headers: MP4 boxes and Matroska elements read, over all
# nesting levels. Entries: table values read plus run steps walked; the
# largest tables allowed above need about 30 million.
HEADER_BUDGET = 2_000_000
ENTRY_BUDGET = 40_000_000
DEADLINE_SECONDS = 20.0
_CLOCK_EVERY = 65_536
# Table values are read in pieces of this size, so the bytes are never held
# twice.
_READ_CHUNK = 1 << 20

# FFprobe prints times with six decimals.
_DECIMALS = 6


class _UnsupportedError(Exception):
    """The file has no index this reader can use exactly."""


def index_format(format_name: str) -> str | None:
    """Which index reader fits FFprobe's ``format_name`` (``None``: none)."""
    names = set(format_name.lower().split(","))
    if names & {"mov", "mp4"}:
        return "mp4"
    if names & {"matroska", "webm"}:
        return "matroska"
    return None


def index_keyframe_times(
    fd: int, size: int, *, container: str, stream_index: int, stream_id: str | None = None
) -> tuple[float, ...] | None:
    """Keyframe presentation times of one video stream from the container index.

    ``fd`` is a file opened for reading of ``size`` bytes, ``container`` one
    of :data:`CONTAINER_INDEX_FORMATS`, ``stream_index`` the FFprobe stream
    index and ``stream_id`` FFprobe's ``id`` of that stream (the MP4 track
    id, for example ``0x1``). Returns ascending times in seconds rounded like
    FFprobe prints them, or ``None`` when the index cannot be used or reading
    it would pass :data:`HEADER_BUDGET`, :data:`ENTRY_BUDGET` or
    :data:`DEADLINE_SECONDS`. It blocks while it reads: run it in a worker.
    """
    reader = _Reader(
        fd,
        size,
        deadline=time.monotonic() + DEADLINE_SECONDS,
        headers=HEADER_BUDGET,
        entries=ENTRY_BUDGET,
    )
    try:
        if container == "mp4":
            times = _mp4_keyframes(reader, stream_index, stream_id)
        elif container == "matroska":
            times = _matroska_keyframes(reader, stream_index)
        else:
            return None
    except _UnsupportedError:
        return None
    result = sorted({round(time, _DECIMALS) for time in times})
    return tuple(result) or None


@dataclass(slots=True)
class _Reader:
    fd: int
    size: int
    deadline: float
    headers: int
    entries: int
    _until_clock: int = field(default=_CLOCK_EVERY, repr=False)

    def read(self, offset: int, length: int, *, limit: int = _MAX_TABLE_BYTES) -> bytes:
        if length < 0 or offset < 0 or length > limit or offset + length > self.size:
            raise _UnsupportedError
        data = os.pread(self.fd, length, offset)
        if len(data) != length:
            raise _UnsupportedError
        return data

    def header(self) -> None:
        """Count one box or element header."""
        self.headers -= 1
        if self.headers < 0:
            raise _UnsupportedError
        self._tick(1)

    def spend(self, units: int = 1) -> None:
        """Count table entries read or walked."""
        self.entries -= units
        if self.entries < 0:
            raise _UnsupportedError
        self._tick(units)

    def _tick(self, units: int) -> None:
        self._until_clock -= units
        if self._until_clock <= 0:
            self._until_clock = _CLOCK_EVERY
            if time.monotonic() > self.deadline:
                raise _UnsupportedError

    def uint32s(self, offset: int, count: int, *, signed: bool = False) -> array[int]:
        """``count`` big-endian 32-bit integers, packed (4 bytes each)."""
        length = 4 * count
        if count < 0 or offset < 0 or length > _MAX_TABLE_BYTES or offset + length > self.size:
            raise _UnsupportedError
        self.spend(count)
        values = array("i" if signed else "I")
        if values.itemsize != 4:  # pragma: no cover - every supported platform
            raise _UnsupportedError
        position = offset
        while position < offset + length:
            values.frombytes(self.read(position, min(_READ_CHUNK, offset + length - position)))
            position += _READ_CHUNK
        if sys.byteorder == "little":
            values.byteswap()
        return values


# --------------------------------------------------------------------------
# MP4 / MOV


def _boxes(reader: _Reader, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """``(type, payload start, end)`` of the boxes between ``start`` and ``end``."""
    position = start
    for _ in range(_MAX_TOP_LEVEL):
        if position >= end:
            return
        if end - position < 8:
            raise _UnsupportedError
        reader.header()
        size, kind = struct.unpack(">I4s", reader.read(position, 8))
        header = 8
        if size == 1:
            (size,) = struct.unpack(">Q", reader.read(position + 8, 8))
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            raise _UnsupportedError
        yield kind, position + header, position + size
        position += size
    raise _UnsupportedError


def _child(reader: _Reader, start: int, end: int, kind: bytes) -> tuple[int, int] | None:
    for found, payload, box_end in _boxes(reader, start, end):
        if found == kind:
            return payload, box_end
    return None


def _need(box: tuple[int, int] | None) -> tuple[int, int]:
    if box is None:
        raise _UnsupportedError
    return box


def _timescale(reader: _Reader, box: tuple[int, int]) -> int:
    """Timescale of an ``mvhd`` or ``mdhd`` box."""
    payload, end = box
    version = reader.read(payload, 1)[0]
    offset = payload + 4 + (16 if version == 1 else 8)
    if offset + 4 > end:
        raise _UnsupportedError
    (scale,) = struct.unpack(">I", reader.read(offset, 4))
    if scale == 0:
        raise _UnsupportedError
    return int(scale)


def _entry_count(reader: _Reader, box: tuple[int, int], width: int, maximum: int) -> int:
    """Entry count of a full box with ``width``-byte entries, checked against the box."""
    payload, end = box
    (count,) = struct.unpack(">I", reader.read(payload + 4, 4))
    if count > maximum or payload + 8 + count * width > end:
        raise _UnsupportedError
    return int(count)


def _mp4_keyframes(reader: _Reader, stream_index: int, stream_id: str | None) -> list[float]:
    moov = _need(_child(reader, 0, reader.size, b"moov"))
    if _child(reader, *moov, b"mvex") is not None:
        raise _UnsupportedError  # fragmented: the samples are in moof boxes
    movie_scale = _timescale(reader, _need(_child(reader, *moov, b"mvhd")))
    trak = _find_track(reader, moov, stream_index, stream_id)

    mdia = _need(_child(reader, *trak, b"mdia"))
    hdlr = _need(_child(reader, *mdia, b"hdlr"))
    if reader.read(hdlr[0] + 8, 4) != b"vide":
        raise _UnsupportedError
    scale = _timescale(reader, _need(_child(reader, *mdia, b"mdhd")))
    stbl = _need(_child(reader, *_need(_child(reader, *mdia, b"minf")), b"stbl"))

    # Decoding times: (sample count, delta) runs.
    stts = _need(_child(reader, *stbl, b"stts"))
    decode = reader.uint32s(stts[0] + 8, 2 * _entry_count(reader, stts, 8, _MAX_SAMPLES))
    sample_count = _run_total(decode)
    if sample_count == 0 or sample_count > _MAX_SAMPLES:
        raise _UnsupportedError

    # Composition offsets, signed as FFmpeg reads them in both box versions.
    offsets: array[int] = array("i")
    ctts = _child(reader, *stbl, b"ctts")
    if ctts is not None:
        count = _entry_count(reader, ctts, 8, sample_count)
        offsets = reader.uint32s(ctts[0] + 8, 2 * count, signed=True)
        if _run_total(offsets) > sample_count:
            raise _UnsupportedError

    # Sync samples (1-based), read only now that the sample count is known.
    stss = _child(reader, *stbl, b"stss")
    if stss is not None:
        count = _entry_count(reader, stss, 4, min(sample_count, _MAX_KEYFRAMES))
        sync = reader.uint32s(stss[0] + 8, count)
        if not sync or sync[0] < 1 or sync[-1] > sample_count:
            raise _UnsupportedError
        if any(later <= earlier for earlier, later in itertools.pairwise(sync)):
            raise _UnsupportedError
        keys: array[int] | range = sync
    elif sample_count <= _MAX_KEYFRAMES:
        keys = range(sample_count)  # every sample is a keyframe (intra-only codecs)
    else:
        raise _UnsupportedError

    first = 0 if stss is None else 1  # stss numbers samples from 1
    compositions = _composition_times(reader, decode, offsets, keys, first=first)
    earliest = _earliest_composition(reader, decode, offsets, sample_count)
    del decode, offsets, keys
    shift, end = _edit_shift(reader, trak, earliest, scale, movie_scale)
    times = [(composition + shift) / scale for composition in compositions]
    if end is not None:
        times = [time for time in times if time < end]
    return times


def _find_track(
    reader: _Reader, moov: tuple[int, int], stream_index: int, stream_id: str | None
) -> tuple[int, int]:
    tracks = [(payload, end) for kind, payload, end in _boxes(reader, *moov) if kind == b"trak"]
    if stream_id is None:
        if stream_index >= len(tracks):
            raise _UnsupportedError
        return tracks[stream_index]
    try:
        wanted = int(stream_id, 0)
    except ValueError as exc:
        raise _UnsupportedError from exc
    for trak in tracks:
        payload, _ = _need(_child(reader, *trak, b"tkhd"))
        version = reader.read(payload, 1)[0]
        (track_id,) = struct.unpack(">I", reader.read(payload + 4 + (16 if version else 8), 4))
        if track_id == wanted:
            return trak
    raise _UnsupportedError


def _runs(values: array[int]) -> Iterator[tuple[int, int]]:
    """``(count, value)`` pairs of a packed run table."""
    pairs = iter(values)
    return zip(pairs, pairs, strict=True)


def _run_total(values: array[int]) -> int:
    """Samples covered by a packed run table; every run must hold at least one."""
    counts = values[0::2]
    if 0 in counts or min(counts, default=1) < 0:
        raise _UnsupportedError
    return sum(counts)


def _composition_times(
    reader: _Reader,
    decode: array[int],
    offsets: array[int],
    keys: array[int] | range,
    *,
    first: int,
) -> array[int]:
    """Composition times of the samples ``keys``, walking the runs once.

    ``keys`` are ascending sample numbers that start at ``first``.
    """
    decode_runs = _runs(decode)
    offset_runs = _runs(offsets)
    run_first = 0  # first sample of the current decoding run
    run_count, delta = 0, 0
    run_start = 0  # decoding time of that sample
    offset_first = 0
    offset_count, offset = 0, 0
    result = array("q")
    for number in keys:
        sample = number - first
        reader.spend()
        while sample >= run_first + run_count:
            run_start += run_count * delta
            run_first += run_count
            run_count, delta = next(decode_runs, (0, 0))
            if run_count == 0:
                raise _UnsupportedError
        while sample >= offset_first + offset_count:
            offset_first += offset_count
            offset_count, offset = next(offset_runs, (0, 0))
            if offset_count == 0:  # no (more) offsets: they are 0
                offset_count, offset = _MAX_SAMPLES + 1, 0
        result.append(run_start + (sample - run_first) * delta + offset)
    return result


def _earliest_composition(
    reader: _Reader, decode: array[int], offsets: array[int], sample_count: int
) -> int:
    """Smallest composition time of any sample.

    Decoding times only grow, so within a stretch where both the decoding
    delta and the offset stay the same the first sample is the earliest, and
    the walk ends once the decoding time plus the smallest offset of the
    table cannot beat the earliest time found.
    """
    smallest_offset = min(offsets[1::2], default=0)
    if sum(offsets[0::2]) < sample_count:
        smallest_offset = min(smallest_offset, 0)  # samples past the table have 0
    decode_runs = _runs(decode)
    offset_runs = _runs(offsets)
    decode_left, delta = next(decode_runs, (0, 0))
    offset_left, offset = next(offset_runs, (_MAX_SAMPLES + 1, 0))
    earliest = offset  # the first sample is decoded at time 0
    time = 0
    while decode_left and time + smallest_offset < earliest:
        reader.spend()
        earliest = min(earliest, time + offset)
        step = min(decode_left, offset_left)
        time += step * delta
        decode_left -= step
        offset_left -= step
        if decode_left == 0:
            decode_left, delta = next(decode_runs, (0, 0))
        if offset_left == 0:
            offset_left, offset = next(offset_runs, (_MAX_SAMPLES + 1, 0))
    return earliest


def _edit_shift(
    reader: _Reader,
    trak: tuple[int, int],
    earliest: int,
    scale: int,
    movie_scale: int,
) -> tuple[int, float | None]:
    """Ticks to add to composition times, and the end of the edit in seconds.

    Only edit lists FFmpeg applies as a plain shift are accepted: an optional
    empty edit followed by one edit at normal rate that starts at or before
    the first composition time (it delays, it does not cut).
    """
    edts = _child(reader, *trak, b"edts")
    if edts is None:
        return 0, None
    elst = _need(_child(reader, *edts, b"elst"))
    version = reader.read(elst[0], 1)[0]
    entry = ">QqhH" if version == 1 else ">IihH"
    count = _entry_count(reader, elst, struct.calcsize(entry), 16)
    data = reader.read(elst[0] + 8, count * struct.calcsize(entry))
    entries = list(struct.iter_unpack(entry, data))
    empty = 0
    if entries and entries[0][1] == -1:
        empty = entries[0][0]
        entries = entries[1:]
    if len(entries) != 1:
        raise _UnsupportedError
    duration, media_time, rate, fraction = entries[0]
    if rate != 1 or fraction != 0 or media_time < 0 or media_time > earliest:
        raise _UnsupportedError
    # FFmpeg rescales the empty edit to the track timescale, rounding half up.
    empty_ticks = (empty * scale + movie_scale // 2) // movie_scale
    end = (empty + duration) / movie_scale if duration else None
    return empty_ticks - media_time, end


# --------------------------------------------------------------------------
# Matroska / WebM

_EBML = 0x1A45DFA3
_SEGMENT = 0x18538067
_SEEK_HEAD = 0x114D9B74
_SEEK = 0x4DBB
_SEEK_ID = 0x53AB
_SEEK_POSITION = 0x53AC
_INFO = 0x1549A966
_TIMESTAMP_SCALE = 0x2AD7B1
_TRACKS = 0x1654AE6B
_TRACK_ENTRY = 0xAE
_TRACK_NUMBER = 0xD7
_TRACK_TYPE = 0x83
_CODEC_ID = 0x86
_TRACK_TIMESTAMP_SCALE = 0x23314F
_CUES = 0x1C53BB6B
_CUE_POINT = 0xBB
_CUE_TIME = 0xB3
_CUE_TRACK_POSITIONS = 0xB7
_CUE_TRACK = 0xF7
_CLUSTER = 0x1F43B675
_VIDEO_TRACK = 1
_UNKNOWN = -1


def _vint(data: bytes | memoryview, position: int, *, keep_marker: bool) -> tuple[int, int]:
    """EBML variable-size integer at ``position``: ``(value, length)``; unknown size is -1."""
    if position >= len(data):
        raise _UnsupportedError
    first = data[position]
    length = 1
    mask = 0x80
    while length <= 8 and not first & mask:
        mask >>= 1
        length += 1
    if length > 8 or position + length > len(data):
        raise _UnsupportedError
    value = first if keep_marker else first & (mask - 1)
    for byte in data[position + 1 : position + length]:
        value = (value << 8) | byte
    if not keep_marker and value == (1 << (7 * length)) - 1:
        return _UNKNOWN, length
    return value, length


def _element_header(reader: _Reader, position: int) -> tuple[int, int, int]:
    """``(id, payload start, payload size or -1)`` of the element at ``position``."""
    reader.header()
    head = reader.read(position, min(12, reader.size - position))
    element_id, id_length = _vint(head, 0, keep_marker=True)
    size, size_length = _vint(head, id_length, keep_marker=False)
    return element_id, position + id_length + size_length, size


def _children(reader: _Reader, data: bytes | memoryview) -> Iterator[tuple[int, memoryview]]:
    """Child elements of an element already read into memory (views, not copies)."""
    view = memoryview(data)
    position = 0
    for _ in range(_MAX_NESTED):
        if position >= len(view):
            return
        reader.header()
        element_id, id_length = _vint(view, position, keep_marker=True)
        size, size_length = _vint(view, position + id_length, keep_marker=False)
        start = position + id_length + size_length
        if size == _UNKNOWN or start + size > len(view):
            raise _UnsupportedError
        yield element_id, view[start : start + size]
        position = start + size
    raise _UnsupportedError


def _uint(data: bytes | memoryview) -> int:
    if len(data) > 8:
        raise _UnsupportedError
    return int.from_bytes(data, "big")


def _matroska_keyframes(reader: _Reader, stream_index: int) -> list[float]:
    element_id, payload, size = _element_header(reader, 0)
    if element_id != _EBML or size == _UNKNOWN:
        raise _UnsupportedError
    element_id, segment, segment_size = _element_header(reader, payload + size)
    if element_id != _SEGMENT:
        raise _UnsupportedError
    segment_end = reader.size if segment_size == _UNKNOWN else segment + segment_size
    if segment_end > reader.size:
        raise _UnsupportedError

    found: dict[int, bytes] = {}
    seek: dict[int, int] = {}
    position = segment
    for _ in range(_MAX_TOP_LEVEL):
        if position >= segment_end:
            break
        element_id, start, size = _element_header(reader, position)
        if element_id == _CLUSTER or size == _UNKNOWN:
            break
        if element_id in (_SEEK_HEAD, _INFO, _TRACKS, _CUES) and element_id not in found:
            limit = _MAX_TABLE_BYTES if element_id == _CUES else _MAX_HEADER_ELEMENT_BYTES
            found[element_id] = reader.read(start, size, limit=limit)
            if element_id == _SEEK_HEAD:
                seek.update(_seek_entries(reader, found[element_id], segment))
        position = start + size

    for element_id in (_INFO, _TRACKS, _CUES):
        if element_id not in found and element_id in seek:
            located, start, size = _element_header(reader, seek[element_id])
            if located != element_id or size == _UNKNOWN:
                raise _UnsupportedError
            limit = _MAX_TABLE_BYTES if element_id == _CUES else _MAX_HEADER_ELEMENT_BYTES
            found[element_id] = reader.read(start, size, limit=limit)
    if _TRACKS not in found or _CUES not in found:
        raise _UnsupportedError

    scale = 1_000_000
    for element_id, data in _children(reader, found.get(_INFO, b"")):
        if element_id == _TIMESTAMP_SCALE:
            scale = _uint(data)
    if scale <= 0:
        raise _UnsupportedError
    track = _matroska_track(reader, found[_TRACKS], stream_index)

    # FFmpeg's time base for Matroska streams is TimestampScale / 1e9.
    base = Fraction(scale, 1_000_000_000)
    times: list[float] = []
    for element_id, point in _children(reader, found[_CUES]):
        if element_id != _CUE_POINT:
            continue
        time: int | None = None
        listed = False
        for child_id, child in _children(reader, point):
            if child_id == _CUE_TIME:
                time = _uint(child)
            elif child_id == _CUE_TRACK_POSITIONS and not listed:
                listed = any(
                    _uint(value) == track
                    for kind, value in _children(reader, child)
                    if kind == _CUE_TRACK
                )
        if time is not None and listed:
            if len(times) >= _MAX_KEYFRAMES:
                raise _UnsupportedError
            times.append(time * base.numerator / base.denominator)
    return times


def _seek_entries(reader: _Reader, data: bytes, segment: int) -> dict[int, int]:
    entries: dict[int, int] = {}
    for element_id, entry in _children(reader, data):
        if element_id != _SEEK:
            continue
        target: int | None = None
        position: int | None = None
        for child_id, child in _children(reader, entry):
            if child_id == _SEEK_ID:
                target = _uint(child)
            elif child_id == _SEEK_POSITION:
                position = _uint(child)
        if target is not None and position is not None and target not in entries:
            entries[target] = segment + position
    return entries


def _matroska_track(reader: _Reader, data: bytes, stream_index: int) -> int:
    """Track number of FFmpeg's stream ``stream_index`` (tracks with a codec, in order)."""
    tracks: list[tuple[int | None, int | None]] = []
    for element_id, entry in _children(reader, data):
        if element_id != _TRACK_ENTRY:
            continue
        number: int | None = None
        kind: int | None = None
        has_codec = False
        for child_id, child in _children(reader, entry):
            if child_id == _TRACK_NUMBER:
                number = _uint(child)
            elif child_id == _TRACK_TYPE:
                kind = _uint(child)
            elif child_id == _CODEC_ID:
                has_codec = bool(child)
            elif child_id == _TRACK_TIMESTAMP_SCALE and child not in (
                struct.pack(">f", 1.0),
                struct.pack(">d", 1.0),
            ):
                raise _UnsupportedError
        if has_codec:
            tracks.append((number, kind))
    if stream_index >= len(tracks):
        raise _UnsupportedError
    number, kind = tracks[stream_index]
    if number is None or kind != _VIDEO_TRACK:
        raise _UnsupportedError
    return number
