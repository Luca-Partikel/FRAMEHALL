"""Codec strings from an fMP4 initialization segment (for HLS master playlists).

HLS players choose a variant by its ``CODECS`` attribute before they download
anything, and Apple devices refuse variants whose string does not match the
stream. The exact values (profile, constraint flags, tier, level) live in the
decoder configuration records that FFmpeg writes into ``init.mp4``: copied
from the source for copied streams, from the encoder for encoded ones. This
module reads them there instead of guessing from analysis results (x265, for
example, writes other constraint flags than Apple's examples show).

The parser only reads: sizes are checked against the data, nesting is
bounded, and anything unexpected raises :class:`MediaProbeError`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from framehall.media.errors import MediaProbeError

__all__ = ["MAX_INIT_SEGMENT_BYTES", "CodecStrings", "codec_strings"]

MAX_INIT_SEGMENT_BYTES = 1024 * 1024
"""Initialization segments are a few kilobytes; anything larger is refused."""

_VISUAL_ENTRIES = {b"avc1", b"avc3", b"hvc1", b"hev1", b"dvh1", b"dvhe", b"av01", b"vp09"}
_AUDIO_ENTRIES = {
    b"mp4a": None,
    b"ac-3": "ac-3",
    b"ec-3": "ec-3",
    b"Opus": "opus",
    b"fLaC": "fLaC",
    b"alac": "alac",
}
_VISUAL_ENTRY_HEADER = 78  # SampleEntry (8) + VisualSampleEntry fields (70)
_AUDIO_ENTRY_HEADER = 28  # SampleEntry (8) + AudioSampleEntry fields (20)
# QuickTime sound description versions 1 and 2 carry more fields.
_AUDIO_ENTRY_EXTRA = {0: 0, 1: 16, 2: 36}
# Dolby Vision profile 8 base layers: compatibility id -> SUPPLEMENTAL-CODECS brand.
_DOLBY_VISION_BRANDS = {1: "db1p", 2: "db2g", 4: "db4h"}
_MP3_OBJECT_TYPES = {0x69, 0x6B}


@dataclass(frozen=True, slots=True)
class CodecStrings:
    """``CODECS`` and ``SUPPLEMENTAL-CODECS`` values of one HLS variant."""

    codecs: tuple[str, ...]
    supplemental: tuple[str, ...] = ()


def codec_strings(init_segment: bytes) -> CodecStrings:
    """Codec strings (RFC 6381 as HLS uses them) of every track in ``init_segment``."""
    if len(init_segment) > MAX_INIT_SEGMENT_BYTES:
        msg = "the initialization segment is too large"
        raise MediaProbeError(msg)
    moov = _child(init_segment, b"moov")
    if moov is None:
        msg = "the initialization segment has no movie box"
        raise MediaProbeError(msg)
    codecs: list[str] = []
    supplemental: list[str] = []
    for trak in _children(moov, b"trak"):
        stsd = _path(trak, (b"mdia", b"minf", b"stbl", b"stsd"))
        if stsd is None or len(stsd) < 8:
            msg = "a track has no sample description"
            raise MediaProbeError(msg)
        # FullBox header (4) and entry_count (4), then the first sample entry.
        for kind, entry in _boxes(stsd[8:]):
            main, extra = _entry_codec(kind, entry)
            codecs.append(main)
            if extra is not None:
                supplemental.append(extra)
            break
    if not codecs:
        msg = "the initialization segment has no tracks"
        raise MediaProbeError(msg)
    return CodecStrings(codecs=tuple(codecs), supplemental=tuple(supplemental))


def _entry_codec(kind: bytes, entry: bytes) -> tuple[str, str | None]:
    if kind in _VISUAL_ENTRIES:
        children = dict(_boxes(entry[_VISUAL_ENTRY_HEADER:]))
        return _video_codec(kind, children)
    if kind in _AUDIO_ENTRIES:
        fixed = _AUDIO_ENTRIES[kind]
        if fixed is not None:
            return fixed, None
        version = _u16(entry, 8)
        start = _AUDIO_ENTRY_HEADER + _AUDIO_ENTRY_EXTRA.get(version, 0)
        return _mp4a_codec(dict(_boxes(entry[start:]))), None
    msg = f"unknown sample entry {kind.decode('latin-1')!r}"
    raise MediaProbeError(msg)


def _video_codec(kind: bytes, children: dict[bytes, bytes]) -> tuple[str, str | None]:
    tag = kind.decode("ascii")
    dolby_vision = children.get(b"dvcC") or children.get(b"dvvC")
    if kind in (b"avc1", b"avc3"):
        config = _need(children, b"avcC", 4)
        return f"{tag}.{config[1]:02x}{config[2]:02x}{config[3]:02x}", None
    if kind in (b"hvc1", b"hev1"):
        main = _hevc_codec(tag, _need(children, b"hvcC", 13))
        if dolby_vision is None:
            return main, None
        profile, level, compatibility = _dolby_vision(dolby_vision)
        brand = _DOLBY_VISION_BRANDS.get(compatibility)
        extra = None if brand is None else f"dvh1.{profile:02d}.{level:02d}/{brand}"
        return main, extra
    if kind in (b"dvh1", b"dvhe"):
        if dolby_vision is None:
            msg = "a Dolby Vision track has no configuration record"
            raise MediaProbeError(msg)
        profile, level, _ = _dolby_vision(dolby_vision)
        return f"{tag}.{profile:02d}.{level:02d}", None
    if kind == b"av01":
        config = _need(children, b"av1C", 3)
        profile = config[1] >> 5
        level = config[1] & 0x1F
        tier = "H" if config[2] & 0x80 else "M"
        depth = 12 if config[2] & 0x20 else 10 if config[2] & 0x40 else 8
        return f"av01.{profile}.{level:02d}{tier}.{depth:02d}", None
    # vp09: VPCodecConfigurationRecord in a FullBox.
    config = _need(children, b"vpcC", 7)
    return f"vp09.{config[4]:02d}.{config[5]:02d}.{config[6] >> 4:02d}", None


def _hevc_codec(tag: str, config: bytes) -> str:
    """ISO/IEC 14496-15 Annex E: ``hvc1.<space><profile>.<flags>.<tier><level>.<constraints>``."""
    space = ("", "A", "B", "C")[config[1] >> 6]
    tier = "H" if config[1] & 0x20 else "L"
    profile = config[1] & 0x1F
    (compatibility,) = struct.unpack(">I", config[2:6])
    reversed_flags = int(f"{compatibility:032b}"[::-1], 2)
    constraints = list(config[6:12])
    while constraints and constraints[-1] == 0:
        constraints.pop()  # trailing zero bytes are omitted
    parts = [tag, f"{space}{profile}", f"{reversed_flags:X}", f"{tier}{config[12]}"]
    parts += [f"{byte:02X}" for byte in constraints]
    return ".".join(parts)


def _dolby_vision(config: bytes) -> tuple[int, int, int]:
    if len(config) < 5:
        msg = "the Dolby Vision configuration record is truncated"
        raise MediaProbeError(msg)
    (fields,) = struct.unpack(">H", config[2:4])
    profile = fields >> 9
    level = (fields >> 3) & 0x3F
    compatibility = config[4] >> 4
    return profile, level, compatibility


def _mp4a_codec(children: dict[bytes, bytes]) -> str:
    esds = _need(children, b"esds", 5)
    data = esds[4:]  # FullBox header
    es = _descriptor(data, 0x03)
    if es is None or len(es) < 3:
        msg = "the AAC configuration has no elementary stream descriptor"
        raise MediaProbeError(msg)
    flags = es[2]
    offset = 3
    if flags & 0x80:
        offset += 2  # dependsOn_ES_ID
    if flags & 0x40:
        if offset >= len(es):
            msg = "the elementary stream descriptor is truncated"
            raise MediaProbeError(msg)
        offset += 1 + es[offset]  # URL
    if flags & 0x20:
        offset += 2  # OCR_ES_Id
    decoder = _descriptor(es[offset:], 0x04)
    if decoder is None or len(decoder) < 13:
        msg = "the AAC configuration has no decoder descriptor"
        raise MediaProbeError(msg)
    object_type = decoder[0]
    if object_type in _MP3_OBJECT_TYPES:
        return "mp4a.40.34"
    if object_type != 0x40:
        return f"mp4a.{object_type:02x}"
    specific = _descriptor(decoder[13:], 0x05)
    if not specific:
        return "mp4a.40.2"
    audio_object_type = specific[0] >> 3
    if audio_object_type == 31 and len(specific) >= 2:
        audio_object_type = 32 + (((specific[0] & 0x07) << 3) | (specific[1] >> 5))
    return f"mp4a.40.{audio_object_type}"


def _descriptor(data: bytes, wanted: int) -> bytes | None:
    """Body of the first MPEG-4 descriptor in ``data`` if it has tag ``wanted``."""
    if len(data) < 2 or data[0] != wanted:
        return None
    size = 0
    offset = 1
    for _ in range(4):
        if offset >= len(data):
            return None
        byte = data[offset]
        offset += 1
        size = (size << 7) | (byte & 0x7F)
        if not byte & 0x80:
            break
    if offset + size > len(data):
        return None
    return data[offset : offset + size]


def _boxes(data: bytes) -> list[tuple[bytes, bytes]]:
    """Top-level boxes of ``data`` as (type, body)."""
    boxes = []
    offset = 0
    while offset + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[offset : offset + 8])
        header = 8
        if size == 1:
            if offset + 16 > len(data):
                break
            (size,) = struct.unpack(">Q", data[offset + 8 : offset + 16])
            header = 16
        elif size == 0:
            size = len(data) - offset
        if size < header or offset + size > len(data):
            msg = "a box in the initialization segment is truncated"
            raise MediaProbeError(msg)
        boxes.append((kind, data[offset + header : offset + size]))
        offset += size
    return boxes


def _child(data: bytes, kind: bytes) -> bytes | None:
    for found, body in _boxes(data):
        if found == kind:
            return body
    return None


def _children(data: bytes, kind: bytes) -> list[bytes]:
    return [body for found, body in _boxes(data) if found == kind]


def _path(data: bytes, kinds: tuple[bytes, ...]) -> bytes | None:
    current: bytes | None = data
    for kind in kinds:
        if current is None:
            return None
        current = _child(current, kind)
    return current


def _need(children: dict[bytes, bytes], kind: bytes, length: int) -> bytes:
    body = children.get(kind)
    if body is None or len(body) < length:
        msg = f"the {kind.decode('latin-1')} record is missing or truncated"
        raise MediaProbeError(msg)
    return body


def _u16(data: bytes, offset: int) -> int:
    if offset + 2 > len(data):
        msg = "a sample entry is truncated"
        raise MediaProbeError(msg)
    return int.from_bytes(data[offset : offset + 2], "big")
