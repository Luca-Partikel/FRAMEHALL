"""Add a Dolby Vision configuration box to an MP4 file, for tests.

FFmpeg cannot encode Dolby Vision, so tests label an HDR10 HEVC file as
Dolby Vision by inserting the ``dvcC``/``dvvC`` box (ETSI TS 103 572) into
its HEVC sample entry. That is enough to test how FRAMEHALL reads and keeps
the signalling; the file carries no Dolby Vision metadata (RPU) itself.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from pathlib import Path

_CONTAINERS = ("mdia", "minf", "stbl", "stsd", "hvc1")
# Bytes between a box header and its first child box.
_CHILD_OFFSET = {"stsd": 8, "hvc1": 78}


def _boxes(data: bytes | bytearray, start: int, end: int) -> Iterator[tuple[int, int, int, str]]:
    """(offset, size, header size, type) of the boxes between ``start`` and ``end``."""
    position = start
    while position + 8 <= end:
        size, kind = struct.unpack(">I4s", data[position : position + 8])
        header = 8
        if size == 1:
            (size,) = struct.unpack(">Q", data[position + 8 : position + 16])
            header = 16
        elif size == 0:
            size = end - position
        yield position, size, header, kind.decode("latin-1")
        position += size


def add_dolby_vision_config(
    source: Path, target: Path, *, profile: int, level: int, compatibility_id: int
) -> None:
    """Copy ``source`` to ``target`` with a Dolby Vision box in its ``hvc1`` entry.

    ``source`` must keep its ``moov`` box after ``mdat`` (no faststart), so
    growing ``moov`` does not move any sample data.
    """
    data = bytearray(source.read_bytes())
    top = {
        kind: (offset, size, header) for offset, size, header, kind in _boxes(data, 0, len(data))
    }
    if "moov" not in top or "mdat" not in top or top["mdat"][0] > top["moov"][0]:
        msg = "the MP4 file needs its moov box after mdat"
        raise ValueError(msg)

    moov = top["moov"]
    chain: list[tuple[int, int, int]] | None = None
    for offset, size, header, kind in _boxes(data, moov[0] + moov[2], moov[0] + moov[1]):
        if kind != "trak":
            continue
        found = [moov, (offset, size, header)]
        start, end = offset + header, offset + size
        for wanted in _CONTAINERS:
            match = next((box for box in _boxes(data, start, end) if box[3] == wanted), None)
            if match is None:
                break
            found.append(match[:3])
            start = match[0] + match[2] + _CHILD_OFFSET.get(wanted, 0)
            end = match[0] + match[1]
        else:
            chain = found
            break
    if chain is None:
        msg = "no hvc1 sample entry found"
        raise ValueError(msg)

    flags = (profile << 9) | (level << 3) | 0b101  # RPU and base layer present, no EL
    payload = bytes((1, 0)) + struct.pack(">HI", flags, compatibility_id << 28) + bytes(16)
    box_type = b"dvcC" if profile <= 7 else b"dvvC"
    box = struct.pack(">I4s", 8 + len(payload), box_type) + payload

    entry_offset, entry_size, _ = chain[-1]
    insert_at = entry_offset + entry_size
    data[insert_at:insert_at] = box
    for offset, _, header in chain:
        if header != 8:
            msg = "64-bit box sizes are not supported"
            raise ValueError(msg)
        (size,) = struct.unpack(">I", data[offset : offset + 4])
        data[offset : offset + 4] = struct.pack(">I", size + len(box))
    target.write_bytes(bytes(data))
