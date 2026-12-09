"""One track of FFmpeg's fMP4 output, for HLS renditions (served by Core).

A stream with several audio streams is written by one FFmpeg run into one
fMP4 output: every piece holds one fragment with a track fragment per track
(video, then each audio stream). HLS players want each audio stream as a
rendition of its own, with its own initialization segment and media
segments. Core cuts those out when it serves them, without FFmpeg:

- :func:`init_tracks` lists the tracks of an initialization segment (track
  ID and handler, in file order, which is FFmpeg's output stream order).
- :func:`track_init` keeps one track of an initialization segment and marks
  it enabled (FFmpeg enables only the default audio track of a file).
- :func:`track_parts` describes one track of a piece as :class:`Part`:
  rewritten ``moof`` boxes and new ``mdat`` headers as bytes, the samples
  as byte ranges of the piece file, which is sent unchanged from disk.

FFmpeg writes these files from hostile media, so nothing here trusts them:
every size is checked against its box and the file, only the layout FFmpeg
writes is accepted (``default-base-is-moof``, a data offset in every track
run, no auxiliary information), the boxes read into memory are bounded, and
anything else raises :class:`MediaProbeError`.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass

from framehall.media.errors import MediaProbeError
from framehall.media.fmp4 import MAX_INIT_SEGMENT_BYTES

__all__ = [
    "MAX_FRAGMENT_BOX_BYTES",
    "MAX_PIECE_BOXES",
    "MAX_PIECE_HEADER_BYTES",
    "Part",
    "init_tracks",
    "track_init",
    "track_parts",
]

MAX_FRAGMENT_BOX_BYTES = 1024 * 1024
"""A ``moof`` holds about 16 bytes per sample: a piece's is a few kilobytes."""
MAX_PIECE_HEADER_BYTES = 2 * 1024 * 1024
"""Bytes of one piece's parts held in memory (rewritten boxes), all fragments together."""
MAX_PIECE_BOXES = 256
"""Top-level boxes in one piece: FFmpeg writes about six."""
_MAX_KEPT_BYTES = 4096  # a styp box is 24 bytes

_HEADER = 8
_LARGE_HEADER = 16
_U32_MAX = 0xFFFF_FFFF
# Top-level boxes of a piece that are read and kept, read and dropped.
_KEPT = {b"styp"}
_DROPPED = {b"sidx", b"free", b"skip", b"prft", b"emsg"}
# Track fragment boxes kept as they are (no file offsets inside).
_TRAF_PLAIN = {b"tfdt", b"sdtp", b"sbgp", b"sgpd", b"subs"}
# tfhd flags
_BASE_DATA_OFFSET = 0x000001
_SAMPLE_DESCRIPTION = 0x000002
_DEFAULT_DURATION = 0x000008
_DEFAULT_SIZE = 0x000010
_DEFAULT_FLAGS = 0x000020
_BASE_IS_MOOF = 0x020000
# trun flags
_DATA_OFFSET = 0x000001
_FIRST_FLAGS = 0x000004
_SAMPLE_FIELDS = ((0x000100, 4), (0x000200, 4), (0x000400, 4), (0x000800, 4))
_SAMPLE_SIZE = 0x000200
_TRACK_ENABLED = 0x000001


@dataclass(frozen=True, slots=True)
class Part:
    """Bytes to send: ``data``, or ``length`` bytes of the piece from ``offset``."""

    data: bytes | None = None
    offset: int = 0
    length: int = 0

    @property
    def size(self) -> int:
        return len(self.data) if self.data is not None else self.length


@dataclass(frozen=True, slots=True)
class _Box:
    kind: bytes
    start: int  # offset of the header
    header: int
    size: int

    @property
    def body_start(self) -> int:
        return self.start + self.header

    @property
    def end(self) -> int:
        return self.start + self.size


# --------------------------------------------------------------------------
# initialization segments


def init_tracks(init: bytes) -> tuple[tuple[int, bytes], ...]:
    """(track ID, handler type such as ``b"vide"`` or ``b"soun"``) of every track, in order."""
    moov = _moov(init)
    tracks = []
    for box in _boxes_in(init, moov.body_start, moov.end):
        if box.kind == b"trak":
            tracks.append((_track_id(init, box), _handler(init, box)))
    if not tracks:
        msg = "the initialization segment has no tracks"
        raise MediaProbeError(msg)
    return tuple(tracks)


def track_init(init: bytes, track_id: int) -> bytes:
    """``init`` with track ``track_id`` only, enabled; other boxes are kept as they are."""
    moov = _moov(init)
    out = bytearray()
    for box in _boxes_in(init, 0, len(init)):
        if box.kind != b"moov":
            out += init[box.start : box.end]
            continue
        children = bytearray()
        found = False
        for child in _boxes_in(init, moov.body_start, moov.end):
            if child.kind == b"trak":
                if _track_id(init, child) != track_id:
                    continue
                if found:
                    msg = f"track {track_id} appears twice"
                    raise MediaProbeError(msg)
                found = True
                children += _enabled_trak(init, child)
            elif child.kind == b"mvex":
                children += _box_bytes(b"mvex", _mvex_for(init, child, track_id))
            else:
                children += init[child.start : child.end]
        if not found:
            msg = f"the initialization segment has no track {track_id}"
            raise MediaProbeError(msg)
        out += _box_bytes(b"moov", bytes(children))
    return bytes(out)


def _moov(init: bytes) -> _Box:
    if len(init) > MAX_INIT_SEGMENT_BYTES:
        msg = "the initialization segment is too large"
        raise MediaProbeError(msg)
    found = [box for box in _boxes_in(init, 0, len(init)) if box.kind == b"moov"]
    if len(found) != 1:
        msg = "the initialization segment needs exactly one movie box"
        raise MediaProbeError(msg)
    return found[0]


def _track_id(data: bytes, trak: _Box) -> int:
    tkhd = _only(data, trak, b"tkhd")
    version = data[tkhd.body_start] if tkhd.size > tkhd.header else None
    offset = {0: 12, 1: 20}.get(version) if version is not None else None
    if offset is None or tkhd.header + offset + 4 > tkhd.size:
        msg = "a track header is truncated or of an unknown version"
        raise MediaProbeError(msg)
    (value,) = struct.unpack_from(">I", data, tkhd.body_start + offset)
    if value == 0:
        msg = "a track has the ID 0"
        raise MediaProbeError(msg)
    return int(value)


def _handler(data: bytes, trak: _Box) -> bytes:
    mdia = _only(data, trak, b"mdia")
    hdlr = _only(data, mdia, b"hdlr")
    if hdlr.size < hdlr.header + 12:
        msg = "a handler box is truncated"
        raise MediaProbeError(msg)
    return data[hdlr.body_start + 8 : hdlr.body_start + 12]


def _enabled_trak(data: bytes, trak: _Box) -> bytes:
    """The track box with the enabled flag set in its header (players skip disabled tracks)."""
    copy = bytearray(data[trak.start : trak.end])
    tkhd = _only(data, trak, b"tkhd")
    flags_at = tkhd.body_start - trak.start + 1  # after the version byte
    flags = int.from_bytes(copy[flags_at : flags_at + 3], "big") | _TRACK_ENABLED
    copy[flags_at : flags_at + 3] = flags.to_bytes(3, "big")
    return bytes(copy)


def _mvex_for(data: bytes, mvex: _Box, track_id: int) -> bytes:
    body = bytearray()
    for child in _boxes_in(data, mvex.body_start, mvex.end):
        if child.kind == b"trex":
            if child.size < child.header + 8:
                msg = "a track extends box is truncated"
                raise MediaProbeError(msg)
            (owner,) = struct.unpack_from(">I", data, child.body_start + 4)
            if owner != track_id:
                continue
        body += data[child.start : child.end]
    return bytes(body)


def _only(data: bytes, parent: _Box, kind: bytes) -> _Box:
    found = [box for box in _boxes_in(data, parent.body_start, parent.end) if box.kind == kind]
    if len(found) != 1:
        msg = f"expected one {kind.decode('latin-1')} box"
        raise MediaProbeError(msg)
    return found[0]


# --------------------------------------------------------------------------
# pieces


def track_parts(read: Callable[[int, int], bytes], size: int, track_id: int) -> tuple[Part, ...]:
    """Track ``track_id`` of a piece of ``size`` bytes, read with ``read(offset, length)``.

    The result is the piece's ``styp``, then for each fragment a ``moof``
    with only this track's fragment (its data offsets rewritten), a new
    ``mdat`` header and the track's samples as ranges of the piece. Segment
    indexes (``sidx``) and other top-level boxes are left out. A fragment
    without this track yields nothing.
    """
    reader = _Reader(read, size)
    parts: list[Part] = []
    offset = 0
    count = 0
    while offset < size:
        count += 1
        if count > MAX_PIECE_BOXES:
            msg = "a piece has too many boxes"
            raise MediaProbeError(msg)
        if sum(len(part.data) for part in parts if part.data is not None) > MAX_PIECE_HEADER_BYTES:
            msg = "a piece has too many fragment boxes"
            raise MediaProbeError(msg)
        box = reader.box(offset, size)
        if box.kind in _KEPT:
            if box.size > _MAX_KEPT_BYTES:
                msg = f"a {box.kind.decode('latin-1')} box is too large"
                raise MediaProbeError(msg)
            parts.append(Part(data=reader.whole(box)))
        elif box.kind == b"moof":
            if box.end >= size:
                msg = "a movie fragment has no media data"
                raise MediaProbeError(msg)
            mdat = reader.box(box.end, size)
            if mdat.kind != b"mdat":
                msg = "a movie fragment is not followed by its media data"
                raise MediaProbeError(msg)
            parts += _fragment(reader.whole(box), box, mdat, track_id)
            box = mdat
        elif box.kind not in _DROPPED:
            msg = f"unexpected {box.kind!r} box in a piece"
            raise MediaProbeError(msg)
        offset = box.end
    return tuple(parts)


class _Reader:
    def __init__(self, read: Callable[[int, int], bytes], size: int) -> None:
        self._read = read
        self._size = size

    def box(self, offset: int, end: int) -> _Box:
        head = self._read(offset, min(_LARGE_HEADER, end - offset))
        return _parse_header(head, 0, len(head), base=offset, limit=end)

    def whole(self, box: _Box) -> bytes:
        if box.size > MAX_FRAGMENT_BOX_BYTES:
            msg = f"a {box.kind.decode('latin-1')} box is too large"
            raise MediaProbeError(msg)
        data = self._read(box.start, box.size)
        if len(data) != box.size:
            msg = "a piece is shorter than its boxes"
            raise MediaProbeError(msg)
        return data


def _fragment(moof: bytes, at: _Box, mdat: _Box, track_id: int) -> list[Part]:
    """One fragment reduced to ``track_id``: ``moof``, ``mdat`` header, sample ranges."""
    local = _Box(at.kind, 0, at.header, at.size)
    header = bytearray()
    trafs: list[_Box] = []
    for child in _boxes_in(moof, local.body_start, local.end):
        if child.kind == b"mfhd":
            header += moof[child.start : child.end]
        elif child.kind == b"traf":
            if _traf_track(moof, child) == track_id:
                trafs.append(child)
        else:
            msg = f"unexpected {child.kind!r} box in a movie fragment"
            raise MediaProbeError(msg)
    if not trafs:
        return []
    if len(trafs) > 1:
        msg = f"track {track_id} has two fragments in one movie fragment"
        raise MediaProbeError(msg)
    traf = bytearray(moof[trafs[0].start : trafs[0].end])
    runs = _runs(moof, trafs[0])
    new_moof_size = _HEADER + len(header) + len(traf)
    payload = new_moof_size + _HEADER
    ranges: list[Part] = []
    for field_at, data_offset, length in runs:
        start = at.start + data_offset
        if start < mdat.body_start or start + length > mdat.end:
            msg = "a track run points outside its media data"
            raise MediaProbeError(msg)
        if payload > 0x7FFF_FFFF:
            msg = "a movie fragment is too large"
            raise MediaProbeError(msg)
        struct.pack_into(">i", traf, field_at - trafs[0].start, payload)
        payload += length
        if length:
            ranges.append(Part(offset=start, length=length))
    data_size = payload - new_moof_size
    if data_size > _U32_MAX:
        msg = "a movie fragment is too large"
        raise MediaProbeError(msg)
    new_moof = struct.pack(">I4s", new_moof_size, b"moof") + bytes(header) + bytes(traf)
    return [Part(data=new_moof + struct.pack(">I4s", data_size, b"mdat")), *ranges]


def _traf_track(moof: bytes, traf: _Box) -> int:
    tfhd = _only(moof, traf, b"tfhd")
    if tfhd.size < tfhd.header + 8:
        msg = "a track fragment header is truncated"
        raise MediaProbeError(msg)
    (track,) = struct.unpack_from(">I", moof, tfhd.body_start + 4)
    return int(track)


def _runs(moof: bytes, traf: _Box) -> list[tuple[int, int, int]]:
    """(position of the data offset field in ``moof``, data offset, bytes) of every track run."""
    tfhd = _only(moof, traf, b"tfhd")
    (flags,) = struct.unpack_from(">I", moof, tfhd.body_start)
    flags &= 0xFFFFFF
    if flags & _BASE_DATA_OFFSET or not flags & _BASE_IS_MOOF:
        msg = "a track fragment does not count from its movie fragment"
        raise MediaProbeError(msg)
    position = tfhd.body_start + 8
    default_size = None
    for flag, length in (
        (_SAMPLE_DESCRIPTION, 4),
        (_DEFAULT_DURATION, 4),
        (_DEFAULT_SIZE, 4),
        (_DEFAULT_FLAGS, 4),
    ):
        if not flags & flag:
            continue
        if position + length > tfhd.end:
            msg = "a track fragment header is truncated"
            raise MediaProbeError(msg)
        if flag == _DEFAULT_SIZE:
            (default_size,) = struct.unpack_from(">I", moof, position)
        position += length

    runs = []
    for child in _boxes_in(moof, traf.body_start, traf.end):
        if child.kind == b"trun":
            runs.append(_run(moof, child, default_size))
        elif child.kind not in _TRAF_PLAIN and child.kind != b"tfhd":
            # saio and senc hold offsets or encryption data: not FFmpeg's plain output.
            msg = f"unexpected {child.kind!r} box in a track fragment"
            raise MediaProbeError(msg)
    if not runs:
        msg = "a track fragment has no track run"
        raise MediaProbeError(msg)
    return runs


def _run(moof: bytes, trun: _Box, default_size: int | None) -> tuple[int, int, int]:
    end = trun.end
    if trun.body_start + 8 > end:
        msg = "a track run is truncated"
        raise MediaProbeError(msg)
    flags, count = struct.unpack_from(">II", moof, trun.body_start)
    flags &= 0xFFFFFF
    if not flags & _DATA_OFFSET:
        msg = "a track run has no data offset"
        raise MediaProbeError(msg)
    position = trun.body_start + 8
    field_at = position
    if position + 4 > end:
        msg = "a track run is truncated"
        raise MediaProbeError(msg)
    (data_offset,) = struct.unpack_from(">i", moof, position)
    position += 4
    if flags & _FIRST_FLAGS:
        position += 4
    record = sum(length for flag, length in _SAMPLE_FIELDS if flags & flag)
    if count and record == 0 and default_size is None:
        msg = "a track run has no sample sizes"
        raise MediaProbeError(msg)
    if position + count * record > end:
        msg = "a track run is truncated"
        raise MediaProbeError(msg)
    if flags & _SAMPLE_SIZE:
        size_at = position + sum(
            length for flag, length in _SAMPLE_FIELDS if flags & flag and flag < _SAMPLE_SIZE
        )
        total = sum(
            struct.unpack_from(">I", moof, size_at + index * record)[0] for index in range(count)
        )
    else:
        if default_size is None and count:
            msg = "a track run has no sample sizes"
            raise MediaProbeError(msg)
        total = (default_size or 0) * count
    if data_offset < 0:
        msg = "a track run points before its movie fragment"
        raise MediaProbeError(msg)
    return field_at, data_offset, total


# --------------------------------------------------------------------------
# boxes


def _boxes_in(data: bytes, start: int, end: int) -> list[_Box]:
    boxes = []
    offset = start
    while offset < end:
        box = _parse_header(data, offset, end, base=0, limit=end)
        boxes.append(box)
        if len(boxes) > MAX_PIECE_BOXES * 16:
            msg = "too many boxes"
            raise MediaProbeError(msg)
        offset = box.end
    return boxes


def _parse_header(data: bytes, offset: int, end: int, *, base: int, limit: int) -> _Box:
    """The box whose header is at ``data[offset:]``; positions are ``base`` + offset."""
    if offset + _HEADER > end:
        msg = "a box header is truncated"
        raise MediaProbeError(msg)
    size, kind = struct.unpack_from(">I4s", data, offset)
    header = _HEADER
    if size == 1:
        if offset + _LARGE_HEADER > end:
            msg = "a box header is truncated"
            raise MediaProbeError(msg)
        (size,) = struct.unpack_from(">Q", data, offset + _HEADER)
        header = _LARGE_HEADER
    elif size == 0:
        size = limit - (base + offset)
    start = base + offset
    if size < header or start + size > limit:
        msg = f"a {kind.decode('latin-1')} box is truncated"
        raise MediaProbeError(msg)
    return _Box(kind=kind, start=start, header=header, size=size)


def _box_bytes(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", _HEADER + len(body), kind) + body
