"""Write Blu-ray PGS (``.sup``) picture subtitles.

FFmpeg can decode PGS but cannot create it from text, so the test media
generator builds the file directly: each cue shows a solid rectangle, which
tests can find in burned-in video frames. Layout follows the Presentation
Graphic Stream format as FFmpeg's ``pgssub`` decoder reads it.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass

_CLOCK = 90_000
_PALETTE = 0x14
_OBJECT = 0x15
_PRESENTATION = 0x16
_WINDOW = 0x17
_END = 0x80
_EPOCH_START = 0x80
_NORMAL = 0x00


@dataclass(frozen=True, slots=True)
class PgsCue:
    """A rectangle of one colour shown from ``start`` to ``end`` seconds."""

    start: float
    end: float
    x: int
    y: int
    width: int
    height: int
    luma: int = 235
    """Y of the rectangle (BT.709 limited range); chroma is neutral grey."""


def pgs_subtitles(cues: Sequence[PgsCue], *, width: int, height: int) -> bytes:
    """A complete ``.sup`` file: one display set per cue plus one that clears it."""
    data = bytearray()
    for number, cue in enumerate(cues):
        pts = round(cue.start * _CLOCK)
        objects = struct.pack(">HBBHH", 0, 0, 0, cue.x, cue.y)
        data += _segment(
            pts, _PRESENTATION, _composition(width, height, 2 * number, _EPOCH_START, 1) + objects
        )
        data += _segment(pts, _WINDOW, _window(cue))
        palette = struct.pack(">BB", 0, 0) + bytes((1, cue.luma, 128, 128, 255))
        data += _segment(pts, _PALETTE, palette)
        rle = _rle(cue.width, cue.height)
        header = struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big")
        data += _segment(pts, _OBJECT, header + struct.pack(">HH", cue.width, cue.height) + rle)
        data += _segment(pts, _END, b"")

        clear = round(cue.end * _CLOCK)
        data += _segment(
            clear, _PRESENTATION, _composition(width, height, 2 * number + 1, _NORMAL, 0)
        )
        data += _segment(clear, _WINDOW, _window(cue))
        data += _segment(clear, _END, b"")
    return bytes(data)


def _segment(pts: int, kind: int, payload: bytes) -> bytes:
    return b"PG" + struct.pack(">IIBH", pts, 0, kind, len(payload)) + payload


def _composition(width: int, height: int, number: int, state: int, objects: int) -> bytes:
    # width, height, frame rate code, composition number, state, palette
    # update flag, palette id, number of composition objects
    return struct.pack(">HHBHBBBB", width, height, 0x10, number, state, 0, 0, objects)


def _window(cue: PgsCue) -> bytes:
    return struct.pack(">BBHHHH", 1, 0, cue.x, cue.y, cue.width, cue.height)


def _rle(width: int, height: int) -> bytes:
    """Every line is one run of palette entry 1, then the end-of-line code."""
    line = (
        bytes((0, 0xC0 | (width >> 8), width & 0xFF, 1))
        if width >= 64
        else bytes((0, 0x80 | width, 1))
    )
    return (line + b"\x00\x00") * height
