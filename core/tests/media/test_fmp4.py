"""Codec strings from hand-built initialization segments (real ones: the fixture tests)."""

from __future__ import annotations

import struct

import pytest

from framehall.media import MAX_INIT_SEGMENT_BYTES, CodecStrings, MediaProbeError, codec_strings


def box(kind: bytes, *children: bytes) -> bytes:
    body = b"".join(children)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def visual_entry(kind: bytes, *children: bytes) -> bytes:
    return box(kind, bytes(78), *children)


def audio_entry(kind: bytes, *children: bytes, version: int = 0) -> bytes:
    fields = bytearray(28)
    fields[8:10] = version.to_bytes(2, "big")
    extra = {0: 0, 1: 16, 2: 36}[version]
    return box(kind, bytes(fields), bytes(extra), *children)


def init(*entries: bytes) -> bytes:
    tracks = [
        box(b"trak", box(b"mdia", box(b"minf", box(b"stbl", box(b"stsd", bytes(8), entry)))))
        for entry in entries
    ]
    return box(b"ftyp", b"iso6\x00\x00\x02\x00") + box(b"moov", box(b"mvhd", bytes(100)), *tracks)


def hvcc(first: int, compatibility: int, constraints: bytes, level: int) -> bytes:
    return box(
        b"hvcC", bytes([1, first]) + struct.pack(">I", compatibility) + constraints + bytes([level])
    )


def dvcc(profile: int, level: int, compatibility: int) -> bytes:
    fields = (profile << 9) | (level << 3) | 0b101
    return box(b"dvcC", bytes([1, 0]) + struct.pack(">H", fields) + bytes([compatibility << 4]))


def descriptor(tag: int, body: bytes) -> bytes:
    size = len(body)
    # Four-byte size encoding, as FFmpeg writes it.
    encoded = bytes(
        [
            0x80 | (size >> 21) & 0x7F,
            0x80 | (size >> 14) & 0x7F,
            0x80 | (size >> 7) & 0x7F,
            size & 0x7F,
        ]
    )
    return bytes([tag]) + encoded + body


def esds(object_type: int, audio_specific: bytes) -> bytes:
    decoder = descriptor(
        0x04, bytes([object_type, 0x15]) + bytes(11) + descriptor(0x05, audio_specific)
    )
    return box(b"esds", bytes(4) + descriptor(0x03, b"\x00\x01\x00" + decoder))


def test_h264_and_aac() -> None:
    segment = init(
        visual_entry(b"avc1", box(b"avcC", bytes([1, 0x64, 0x00, 0x28, 0xFF]))),
        audio_entry(b"mp4a", esds(0x40, bytes([0x11, 0x90]))),
    )
    assert codec_strings(segment) == CodecStrings(codecs=("avc1.640028", "mp4a.40.2"))


@pytest.mark.parametrize(
    ("first", "compatibility", "constraints", "level", "expected"),
    [
        # x265 Main: compatible with Main and Main 10, progressive and frame-only.
        (0x01, 0x60000000, bytes([0x90, 0, 0, 0, 0, 0]), 93, "hvc1.1.6.L93.90"),
        (0x02, 0x20000000, bytes([0xB0, 0, 0, 0, 0, 0]), 150, "hvc1.2.4.L150.B0"),
        # High tier, profile space 1 and a constraint byte after zeros.
        (0x62, 0x20000000, bytes([0xB0, 0, 0x23, 0, 0, 0]), 120, "hvc1.A2.4.H120.B0.00.23"),
        (0x01, 0x60000000, bytes(6), 90, "hvc1.1.6.L90"),
    ],
)
def test_hevc(
    first: int, compatibility: int, constraints: bytes, level: int, expected: str
) -> None:
    segment = init(visual_entry(b"hvc1", hvcc(first, compatibility, constraints, level)))
    assert codec_strings(segment).codecs == (expected,)


def test_dolby_vision() -> None:
    profile_8 = init(
        visual_entry(b"hvc1", hvcc(0x02, 0x20000000, bytes([0x90]) + bytes(5), 150), dvcc(8, 6, 1))
    )
    assert codec_strings(profile_8) == CodecStrings(
        codecs=("hvc1.2.4.L150.90",), supplemental=("dvh1.08.06/db1p",)
    )
    hlg_base = init(visual_entry(b"hvc1", hvcc(0x02, 0x20000000, bytes(6), 150), dvcc(8, 7, 4)))
    assert codec_strings(hlg_base).supplemental == ("dvh1.08.07/db4h",)
    # Compatibility 0 (no usable base layer) has no supplemental brand.
    unknown = init(visual_entry(b"hvc1", hvcc(0x02, 0x20000000, bytes(6), 150), dvcc(8, 6, 0)))
    assert codec_strings(unknown).supplemental == ()
    profile_5 = init(visual_entry(b"dvh1", hvcc(0x02, 0x20000000, bytes(6), 150), dvcc(5, 9, 0)))
    assert codec_strings(profile_5).codecs == ("dvh1.05.09",)


def test_av1_and_vp9() -> None:
    av1 = init(visual_entry(b"av01", box(b"av1C", bytes([0x81, 0x08, 0x4C, 0x00]))))
    assert codec_strings(av1).codecs == ("av01.0.08M.10",)
    av1_high = init(visual_entry(b"av01", box(b"av1C", bytes([0x81, 0x2D, 0xE0]))))
    assert codec_strings(av1_high).codecs == ("av01.1.13H.12",)
    vp9 = init(visual_entry(b"vp09", box(b"vpcC", bytes([1, 0, 0, 0, 0, 31, 0x82, 1, 1, 1]))))
    assert codec_strings(vp9).codecs == ("vp09.00.31.08",)


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (audio_entry(b"ac-3", box(b"dac3", bytes(3))), "ac-3"),
        (audio_entry(b"ec-3", box(b"dec3", bytes(5))), "ec-3"),
        (audio_entry(b"Opus", box(b"dOps", bytes(11))), "opus"),
        (audio_entry(b"fLaC", box(b"dfLa", bytes(4))), "fLaC"),
        (audio_entry(b"alac", box(b"alac", bytes(28))), "alac"),
        # HE-AAC v1 (5), v2 (29) and an escaped object type (32 + 10 = 42).
        (audio_entry(b"mp4a", esds(0x40, bytes([0x2B, 0x92]))), "mp4a.40.5"),
        (audio_entry(b"mp4a", esds(0x40, bytes([0xEB, 0x10]))), "mp4a.40.29"),
        (audio_entry(b"mp4a", esds(0x40, bytes([0xF9, 0x40]))), "mp4a.40.42"),
        (audio_entry(b"mp4a", esds(0x6B, b"")), "mp4a.40.34"),
        (audio_entry(b"mp4a", esds(0xA5, b"")), "mp4a.a5"),
        (audio_entry(b"mp4a", esds(0x40, bytes([0x12, 0x10])), version=1), "mp4a.40.2"),
    ],
)
def test_audio(entry: bytes, expected: str) -> None:
    assert codec_strings(init(entry)).codecs == (expected,)


@pytest.mark.parametrize(
    ("segment", "message"),
    [
        (b"", "no movie box"),
        (box(b"ftyp", b"iso6"), "no movie box"),
        (box(b"moov", box(b"mvhd", bytes(100))), "no tracks"),
        (box(b"moov", box(b"trak", box(b"mdia"))), "no sample description"),
        (init(visual_entry(b"mp4v")), "unknown sample entry"),
        (init(visual_entry(b"avc1")), "avcC record is missing"),
        (
            init(visual_entry(b"hvc1", box(b"hvcC", bytes(5)))),
            "hvcC record is missing or truncated",
        ),
        (init(visual_entry(b"dvh1", hvcc(2, 0, bytes(6), 150))), "no configuration record"),
        (
            init(visual_entry(b"hvc1", hvcc(2, 0, bytes(6), 150), box(b"dvcC", bytes(2)))),
            "truncated",
        ),
        (init(audio_entry(b"mp4a", box(b"esds", bytes(8)))), "no elementary stream"),
        (struct.pack(">I4s", 500, b"moov") + bytes(20), "truncated"),
    ],
)
def test_damaged_segments(segment: bytes, message: str) -> None:
    with pytest.raises(MediaProbeError, match=message):
        codec_strings(segment)


def test_size_limit() -> None:
    with pytest.raises(MediaProbeError, match="too large"):
        codec_strings(bytes(MAX_INIT_SEGMENT_BYTES + 1))
