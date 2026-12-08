"""Keyframe times from container indexes, on small synthetic files.

The files hold only the structures the index reader looks at (no media
data); the fixture tests compare the reader with FFprobe on real files.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import pytest

from framehall.media.containers import index_format, index_keyframe_times

# --------------------------------------------------------------------------
# MP4 writer


def box(kind: bytes, *children: bytes) -> bytes:
    payload = b"".join(children)
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def full_box(kind: bytes, version: int, payload: bytes) -> bytes:
    return box(kind, struct.pack(">I", version << 24) + payload)


def table(kind: bytes, entries: Sequence[tuple[int, ...]], fmt: str, version: int = 0) -> bytes:
    body = struct.pack(">I", len(entries)) + b"".join(struct.pack(fmt, *e) for e in entries)
    return full_box(kind, version, body)


def mvhd(scale: int) -> bytes:
    return full_box(b"mvhd", 0, struct.pack(">III", 0, 0, scale) + bytes(88))


def tkhd(track_id: int, version: int = 0) -> bytes:
    times = struct.pack(">QQ", 0, 0) if version else struct.pack(">II", 0, 0)
    return full_box(b"tkhd", version, times + struct.pack(">I", track_id) + bytes(60))


def mdhd(scale: int) -> bytes:
    return full_box(b"mdhd", 0, struct.pack(">III", 0, 0, scale) + bytes(8))


def hdlr(handler: bytes) -> bytes:
    return full_box(b"hdlr", 0, bytes(4) + handler + bytes(13))


def trak(
    *,
    track_id: int = 1,
    handler: bytes = b"vide",
    scale: int = 1000,
    stts: Sequence[tuple[int, int]] = ((10, 100),),
    ctts: Sequence[tuple[int, int]] | None = None,
    ctts_version: int = 0,
    stss: Sequence[int] | None = (1, 6),
    elst: Sequence[tuple[int, int]] | None = None,
    elst_rate: int = 1,
) -> bytes:
    stbl = [table(b"stts", stts, ">II")]
    if ctts is not None:
        stbl.append(table(b"ctts", ctts, ">Ii", ctts_version))
    if stss is not None:
        stbl.append(table(b"stss", [(n,) for n in stss], ">I"))
    parts = [tkhd(track_id)]
    if elst is not None:
        entries = [(duration, media_time, elst_rate, 0) for duration, media_time in elst]
        parts.append(box(b"edts", table(b"elst", entries, ">IihH")))
    media = box(b"mdia", mdhd(scale), hdlr(handler), box(b"minf", box(b"stbl", *stbl)))
    return box(b"trak", *parts, media)


def mp4(*traks: bytes, movie_scale: int = 1000, fragmented: bool = False) -> bytes:
    moov = [mvhd(movie_scale), *traks]
    if fragmented:
        moov.append(box(b"mvex"))
    return box(b"ftyp", b"isom" + bytes(4)) + box(b"mdat", bytes(64)) + box(b"moov", *moov)


# --------------------------------------------------------------------------
# Matroska writer


def ebml_id(value: int) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def ebml_size(size: int) -> bytes:
    return bytes([0x01]) + size.to_bytes(7, "big")  # 8-byte size, always valid


def element(element_id: int, *children: bytes) -> bytes:
    payload = b"".join(children)
    return ebml_id(element_id) + ebml_size(len(payload)) + payload


def uint(element_id: int, value: int) -> bytes:
    return element(element_id, value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big"))


def track_entry(number: int, kind: int, codec: bytes | None = b"V_MPEG4/ISO/AVC") -> bytes:
    children = [uint(0xD7, number), uint(0x83, kind)]
    if codec is not None:
        children.append(element(0x86, codec))
    return element(0xAE, *children)


def cues(points: Sequence[tuple[int, Sequence[int]]]) -> bytes:
    return element(
        0x1C53BB6B,
        *(
            element(
                0xBB,
                uint(0xB3, time),
                *(element(0xB7, uint(0xF7, track), uint(0xF1, 0)) for track in tracks),
            )
            for time, tracks in points
        ),
    )


def matroska(
    *,
    tracks: Sequence[bytes] = (),
    cue_points: Sequence[tuple[int, Sequence[int]]] = (),
    scale: int | None = None,
    cues_inline: bool = False,
    seek_head: bool = True,
    unknown_size: bool = False,
) -> bytes:
    header = element(0x1A45DFA3, element(0x4282, b"matroska"))
    info = element(0x1549A966, *([uint(0x2AD7B1, scale)] if scale else []))
    track_list = element(0x1654AE6B, *(tracks or [track_entry(1, 1), track_entry(2, 2)]))
    cue_data = cues(cue_points)
    cluster = element(0x1F43B675, uint(0xE7, 0), bytes(32))

    def seek_head_for(position: int) -> bytes:
        target = element(0x53AB, ebml_id(0x1C53BB6B))
        where = element(0x53AC, position.to_bytes(8, "big"))
        return element(0x114D9B74, element(0x4DBB, target, where))

    # Positions count from the start of the Segment's payload.
    head_length = len(seek_head_for(0)) if seek_head else 0
    if cues_inline:
        layout = [info, track_list, cue_data, cluster]
    else:
        layout = [info, track_list, cluster, cue_data]
    cues_position = head_length + sum(len(part) for part in layout[: layout.index(cue_data)])
    body = (seek_head_for(cues_position) if seek_head else b"") + b"".join(layout)
    size = b"\x01" + b"\xff" * 7 if unknown_size else ebml_size(len(body))
    return header + ebml_id(0x18538067) + size + body


# --------------------------------------------------------------------------


@contextmanager
def opened(tmp_path: Path, data: bytes) -> Iterator[tuple[int, int]]:
    path = tmp_path / "file"
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY)
    try:
        yield fd, len(data)
    finally:
        os.close(fd)


def read(
    tmp_path: Path,
    data: bytes,
    container: str,
    stream_index: int = 0,
    stream_id: str | None = None,
) -> tuple[float, ...] | None:
    with opened(tmp_path, data) as (fd, size):
        return index_keyframe_times(
            fd, size, container=container, stream_index=stream_index, stream_id=stream_id
        )


@pytest.mark.parametrize(
    ("format_name", "expected"),
    [
        ("mov,mp4,m4a,3gp,3g2,mj2", "mp4"),
        ("matroska,webm", "matroska"),
        ("mpegts", None),
        ("avi", None),
    ],
)
def test_index_format(format_name: str, expected: str | None) -> None:
    assert index_format(format_name) == expected


# MP4 ---------------------------------------------------------------------


def test_mp4_sync_samples(tmp_path: Path) -> None:
    data = mp4(trak(stss=(1, 4, 9)))
    assert read(tmp_path, data, "mp4") == (0.0, 0.3, 0.8)


def test_mp4_without_sync_table_every_sample_is_a_keyframe(tmp_path: Path) -> None:
    data = mp4(trak(stts=((4, 250),), stss=None))
    assert read(tmp_path, data, "mp4") == (0.0, 0.25, 0.5, 0.75)


def test_mp4_composition_offsets_and_edit_list(tmp_path: Path) -> None:
    # B-frames: offsets delay presentation by 200 ticks; the edit list removes it.
    ctts = ((1, 200), (1, 500), (1, 0), (1, 0), (1, 200), (5, 200))
    data = mp4(trak(ctts=ctts, stss=(1, 5), elst=((1000, 200),)))
    assert read(tmp_path, data, "mp4") == (0.0, 0.4)


def test_mp4_empty_edit_delays_the_track(tmp_path: Path) -> None:
    data = mp4(
        trak(scale=16000, stts=((10, 1600),), stss=(1, 6), elst=((23, -1), (1000, 0))),
        movie_scale=1000,
    )
    # 23 ms of the movie timescale become 368 ticks of the track.
    assert read(tmp_path, data, "mp4") == (0.023, 0.523)


def test_mp4_negative_composition_offsets(tmp_path: Path) -> None:
    ctts = ((1, 0), (1, 300), (2, -100), (6, 0))
    data = mp4(trak(ctts=ctts, ctts_version=1, stss=(1, 6)))
    assert read(tmp_path, data, "mp4") == (0.0, 0.5)


def test_mp4_edit_end_drops_later_keyframes(tmp_path: Path) -> None:
    data = mp4(trak(stss=(1, 4, 9), elst=((500, 0),)))
    assert read(tmp_path, data, "mp4") == (0.0, 0.3)


def test_mp4_track_by_id_and_by_index(tmp_path: Path) -> None:
    audio = trak(track_id=1, handler=b"soun", stss=None)
    video = trak(track_id=7, stss=(1, 3))
    data = mp4(audio, video)
    assert read(tmp_path, data, "mp4", stream_index=1, stream_id="0x7") == (0.0, 0.2)
    assert read(tmp_path, data, "mp4", stream_index=1) == (0.0, 0.2)
    # The audio track is not a video track; an unknown id finds nothing.
    assert read(tmp_path, data, "mp4", stream_index=0, stream_id="0x1") is None
    assert read(tmp_path, data, "mp4", stream_index=1, stream_id="0x9") is None
    assert read(tmp_path, data, "mp4", stream_index=2) is None
    assert read(tmp_path, data, "mp4", stream_index=1, stream_id="video") is None


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(mp4(trak(), fragmented=True), id="fragmented"),
        pytest.param(mp4(trak(elst=((1000, 300),))), id="edit-cuts-media"),
        pytest.param(mp4(trak(elst=((500, 0), (500, 0)))), id="two-edits"),
        pytest.param(mp4(trak(elst=((1000, 0),), elst_rate=2)), id="edit-rate"),
        pytest.param(mp4(trak(stss=(3, 2))), id="sync-not-ascending"),
        pytest.param(mp4(trak(stss=(1, 11))), id="sync-past-the-end"),
        pytest.param(mp4(trak(stss=())), id="empty-sync-table"),
        pytest.param(mp4(trak(stts=())), id="no-samples"),
        pytest.param(mp4(trak(ctts=((11, 0),))), id="too-many-offsets"),
        pytest.param(box(b"ftyp", b"isom") + box(b"mdat", bytes(8)), id="no-moov"),
        pytest.param(mp4(trak())[:-20], id="truncated"),
        pytest.param(struct.pack(">I4s", 4, b"moov"), id="box-too-small"),
        pytest.param(struct.pack(">I4s", 1000, b"moov") + bytes(8), id="box-past-the-end"),
        pytest.param(b"\x00\x00\x00", id="tiny"),
        pytest.param(b"", id="empty"),
    ],
)
def test_mp4_without_usable_index(tmp_path: Path, data: bytes) -> None:
    assert read(tmp_path, data, "mp4") is None


def test_mp4_huge_table_is_refused(tmp_path: Path) -> None:
    # A count that claims more entries than the box holds.
    stts = full_box(b"stts", 0, struct.pack(">I", 0xFFFFFFFF) + struct.pack(">II", 1, 1))
    data = mp4(trak()).replace(table(b"stts", ((10, 100),), ">II"), stts)
    assert read(tmp_path, data, "mp4") is None


# Matroska ------------------------------------------------------------------


def test_matroska_cues_at_the_end(tmp_path: Path) -> None:
    data = matroska(cue_points=[(0, [1]), (0, [2]), (4004, [1, 2]), (7341, [1])])
    assert read(tmp_path, data, "matroska") == (0.0, 4.004, 7.341)


def test_matroska_cues_before_the_clusters(tmp_path: Path) -> None:
    data = matroska(cue_points=[(0, [1]), (2000, [1])], cues_inline=True, seek_head=False)
    assert read(tmp_path, data, "matroska") == (0.0, 2.0)


def test_matroska_unknown_segment_size(tmp_path: Path) -> None:
    data = matroska(cue_points=[(0, [1]), (2000, [1])], unknown_size=True)
    assert read(tmp_path, data, "matroska") == (0.0, 2.0)


def test_matroska_timestamp_scale(tmp_path: Path) -> None:
    data = matroska(cue_points=[(0, [1]), (40_040, [1])], scale=100_000)
    assert read(tmp_path, data, "matroska") == (0.0, 4.004)


def test_matroska_stream_index_counts_tracks_with_a_codec(tmp_path: Path) -> None:
    tracks = [track_entry(1, 2, codec=None), track_entry(2, 2), track_entry(3, 1)]
    data = matroska(tracks=tracks, cue_points=[(0, [3]), (1000, [3]), (500, [2])])
    assert read(tmp_path, data, "matroska", stream_index=1) == (0.0, 1.0)
    assert read(tmp_path, data, "matroska", stream_index=0) is None  # audio
    assert read(tmp_path, data, "matroska", stream_index=2) is None


def test_matroska_track_timestamp_scale_is_refused(tmp_path: Path) -> None:
    entry = element(
        0xAE,
        uint(0xD7, 1),
        uint(0x83, 1),
        element(0x86, b"V_MPEG4/ISO/AVC"),
        element(0x23314F, struct.pack(">f", 2.0)),
    )
    data = matroska(tracks=[entry], cue_points=[(0, [1])])
    assert read(tmp_path, data, "matroska") is None
    entry = entry.replace(struct.pack(">f", 2.0), struct.pack(">f", 1.0))
    assert read(tmp_path, matroska(tracks=[entry], cue_points=[(0, [1])]), "matroska") == (0.0,)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(matroska(cue_points=[(0, [2])]), id="no-cue-for-the-track"),
        pytest.param(matroska(cue_points=[], seek_head=False), id="no-cues"),
        pytest.param(matroska(cue_points=[(0, [1])])[:-5], id="truncated"),
        pytest.param(element(0x1A45DFA3) + element(0x1F43B675), id="no-segment"),
        pytest.param(b"\x00" * 16, id="invalid-vint"),
        pytest.param(b"", id="empty"),
    ],
)
def test_matroska_without_usable_index(tmp_path: Path, data: bytes) -> None:
    assert read(tmp_path, data, "matroska") is None


def test_unknown_container(tmp_path: Path) -> None:
    assert read(tmp_path, mp4(trak()), "mpegts") is None
