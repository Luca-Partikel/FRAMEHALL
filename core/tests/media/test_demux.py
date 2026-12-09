"""One track of a multi-track fMP4 stream (HLS audio renditions): hand-built boxes, real FFmpeg."""

from __future__ import annotations

import json
import os
import struct
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from framehall.media import (
    MAX_INIT_SEGMENT_BYTES,
    MediaProbeError,
    MediaTools,
    Part,
    codec_strings,
    demux,
    init_tracks,
    track_init,
    track_parts,
)

# --------------------------------------------------------------------------
# hand-built boxes


def box(kind: bytes, *children: bytes) -> bytes:
    body = b"".join(children)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def full(kind: bytes, version: int, flags: int, payload: bytes) -> bytes:
    return box(kind, struct.pack(">I", (version << 24) | flags) + payload)


def trak(track_id: int, handler: bytes, *, flags: int = 0, version: int = 0) -> bytes:
    times = bytes(8) if version == 0 else bytes(16)
    tkhd = full(b"tkhd", version, flags, times + struct.pack(">I", track_id) + bytes(60))
    hdlr = full(b"hdlr", 0, 0, bytes(4) + handler + bytes(13))
    return box(b"trak", tkhd, box(b"mdia", hdlr))


def trex(track_id: int) -> bytes:
    return full(b"trex", 0, 0, struct.pack(">IIIII", track_id, 1, 0, 0, 0))


def init(*traks: bytes, trexes: tuple[int, ...] = (1, 2, 3)) -> bytes:
    mvex = box(b"mvex", *(trex(track) for track in trexes))
    return box(b"ftyp", b"iso6\x00\x00\x02\x00") + box(
        b"moov", full(b"mvhd", 0, 0, bytes(96)), *traks, mvex, box(b"udta")
    )


INIT = init(trak(1, b"vide", flags=3), trak(2, b"soun", flags=2), trak(3, b"soun", flags=2))


def traf(track_id: int, data_offset: int | None, sizes: list[int], **options: int) -> bytes:
    tfhd_flags = options.get("tfhd_flags", 0x020000)
    tfhd = full(b"tfhd", 0, tfhd_flags, struct.pack(">I", track_id))
    trun_flags = options.get("trun_flags", 0x000201 if data_offset is not None else 0x000200)
    payload = struct.pack(">I", len(sizes))
    if data_offset is not None:
        payload += struct.pack(">i", data_offset)
    payload += b"".join(struct.pack(">I", size) for size in sizes)
    trun = full(b"trun", 0, trun_flags, payload)
    tfdt = full(b"tfdt", 1, 0, struct.pack(">Q", 90000))
    return box(b"traf", tfhd, tfdt, trun)


def piece(tracks: dict[int, bytes], *, extra: bytes = b"", order: list[int] | None = None) -> bytes:
    """styp, a sidx, then one fragment holding ``tracks`` (track ID: sample bytes)."""
    order = order or list(tracks)
    mfhd = full(b"mfhd", 0, 0, struct.pack(">I", 7))

    def moof(offsets: dict[int, int]) -> bytes:
        trafs = [traf(track, offsets[track], [len(tracks[track])]) for track in order]
        return box(b"moof", mfhd, *trafs)

    size = len(moof(dict.fromkeys(order, 0)))
    offsets, position = {}, size + 8
    for track in order:
        offsets[track] = position
        position += len(tracks[track])
    data = b"".join(tracks[track] for track in order)
    head = box(b"styp", b"msdh\x00\x00\x00\x00msdhmsix") + full(b"sidx", 1, 0, bytes(32))
    return head + extra + moof(offsets) + box(b"mdat", data)


def cut(data: bytes, track: int) -> tuple[Part, ...]:
    return track_parts(lambda offset, length: data[offset : offset + length], len(data), track)


def joined(data: bytes, parts: tuple[Part, ...]) -> bytes:
    return b"".join(
        part.data if part.data is not None else data[part.offset : part.offset + part.length]
        for part in parts
    )


def top(data: bytes) -> list[bytes]:
    kinds, offset = [], 0
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        kinds.append(kind)
        offset += size
    return kinds


def samples(fragment: bytes, track: int) -> bytes:
    """The samples a reader finds for ``track`` through the fragment's data offsets."""
    moof_size = struct.unpack_from(">I", fragment, 0)[0]
    assert fragment[4:8] == b"moof"
    position = fragment.index(b"trun") + 4  # after the type
    flags, count, data_offset = struct.unpack_from(">IIi", fragment, position)
    sizes = struct.unpack_from(f">{count}I", fragment, position + 12)
    assert flags & 0x1
    assert fragment[moof_size + 4 : moof_size + 8] == b"mdat"
    del track
    return fragment[data_offset : data_offset + sum(sizes)]


def test_tracks_of_an_init_segment() -> None:
    assert init_tracks(INIT) == ((1, b"vide"), (2, b"soun"), (3, b"soun"))
    version_1 = init(trak(5, b"soun", version=1), trexes=(5,))
    assert init_tracks(version_1) == ((5, b"soun"),)


def test_one_track_of_an_init_segment_is_enabled() -> None:
    english = track_init(INIT, 3)
    assert init_tracks(english) == ((3, b"soun"),)
    tkhd = english.index(b"tkhd") + 4
    assert struct.unpack_from(">I", english, tkhd)[0] & 0xFFFFFF == 0x3  # enabled added
    assert english.count(b"trex") == 1
    assert struct.unpack_from(">I", english, english.index(b"trex") + 8)[0] == 3
    # Everything else stays: file type, movie header, user data.
    assert top(english) == [b"ftyp", b"moov"]
    assert b"mvhd" in english
    assert b"udta" in english
    video = track_init(INIT, 1)
    assert init_tracks(video) == ((1, b"vide"),)


def test_init_segments_that_are_refused() -> None:
    with pytest.raises(MediaProbeError, match="no track 4"):
        track_init(INIT, 4)
    twice = init(trak(2, b"soun"), trak(2, b"soun"))
    with pytest.raises(MediaProbeError, match="appears twice"):
        track_init(twice, 2)
    with pytest.raises(MediaProbeError, match="exactly one movie box"):
        init_tracks(box(b"ftyp", bytes(8)))
    with pytest.raises(MediaProbeError, match="no tracks"):
        init_tracks(init())
    with pytest.raises(MediaProbeError, match="truncated"):
        init_tracks(INIT[:-3])
    with pytest.raises(MediaProbeError, match="too large"):
        init_tracks(INIT + box(b"free", bytes(MAX_INIT_SEGMENT_BYTES)))
    unknown = init(trak(1, b"vide", version=2))
    with pytest.raises(MediaProbeError, match="unknown version"):
        init_tracks(unknown)
    zero = init(trak(0, b"vide"))
    with pytest.raises(MediaProbeError, match="ID 0"):
        init_tracks(zero)


def test_one_track_of_a_piece() -> None:
    tracks = {1: b"V" * 50, 2: b"a" * 7, 3: b"E" * 11}
    data = piece(tracks)
    for track, expected in tracks.items():
        parts = cut(data, track)
        fragment = joined(data, parts)
        # styp kept, sidx left out, one fragment with only this track.
        assert top(fragment) == [b"styp", b"moof", b"mdat"]
        assert fragment.count(b"traf") == 1
        moof = fragment[fragment.index(b"moof") - 4 :]
        assert samples(moof, track) == expected
        assert moof.endswith(expected)
        # The samples are sent from the piece, not copied into memory.
        assert parts[-1] == Part(offset=data.index(expected), length=len(expected))
        assert sum(part.size for part in parts) == len(fragment)


def test_a_piece_without_the_track_gives_nothing() -> None:
    data = piece({1: b"V" * 9, 2: b"a" * 3})
    assert [part.data[4:8] for part in cut(data, 3) if part.data] == [b"styp"]


def test_pieces_that_are_refused() -> None:
    good = piece({1: b"V" * 9, 2: b"a" * 3})
    mfhd = full(b"mfhd", 0, 0, struct.pack(">I", 1))

    def fragment(*trafs: bytes, mdat: bytes = b"a" * 64) -> bytes:
        return box(b"moof", mfhd, *trafs) + box(b"mdat", mdat)

    cases = {
        "does not count from its movie fragment": fragment(
            traf(2, 40, [3], tfhd_flags=0x000001 | 0x020000)
        ),
        "no data offset": fragment(traf(2, None, [3])),
        "points outside its media data": fragment(traf(2, 200, [3])),
        "points before its movie fragment": fragment(traf(2, -4, [3])),
        "two fragments": fragment(traf(2, 60, [1]), traf(2, 61, [1])),
        "not followed by its media data": box(b"moof", mfhd, traf(2, 60, [1])) + box(b"free"),
        "no media data": box(b"moof", mfhd, traf(2, 60, [1])),
        "unexpected b'moov'": box(b"moov") + good,
        "unexpected b'mdat'": box(b"mdat", b"x") + good,
        "unexpected b'saio'": fragment(box(b"traf", *_traf_children(2), box(b"saio", bytes(12)))),
        "unexpected b'pssh'": box(b"moof", mfhd, box(b"pssh")) + box(b"mdat"),
        "no track run": fragment(box(b"traf", *_traf_children(2)[:2])),
        "truncated": good[:-1],
        "no sample sizes": fragment(traf(2, 60, [3], trun_flags=0x000001)),
    }
    for message, data in cases.items():
        with pytest.raises(MediaProbeError, match=message):
            cut(data, 2)


def _traf_children(track: int) -> list[bytes]:
    whole = traf(track, 60, [3])
    children, offset = [], 8
    while offset < len(whole):
        size = struct.unpack_from(">I", whole, offset)[0]
        children.append(whole[offset : offset + size])
        offset += size
    return children


def test_default_sample_sizes_count(monkeypatch: pytest.MonkeyPatch) -> None:
    mfhd = full(b"mfhd", 0, 0, struct.pack(">I", 1))
    tfhd = full(b"tfhd", 0, 0x020000 | 0x000010, struct.pack(">II", 2, 4))
    trun = full(b"trun", 0, 0x000001, struct.pack(">Ii", 3, 0))
    moof_size = len(box(b"moof", mfhd, box(b"traf", tfhd, trun)))
    trun = full(b"trun", 0, 0x000001, struct.pack(">Ii", 3, moof_size + 8))
    data = box(b"moof", mfhd, box(b"traf", tfhd, trun)) + box(b"mdat", b"abcdefghijkl")
    parts = cut(data, 2)
    assert parts[-1] == Part(offset=moof_size + 8, length=12)

    monkeypatch.setattr(demux, "MAX_FRAGMENT_BOX_BYTES", 16)
    with pytest.raises(MediaProbeError, match="moof box is too large"):
        cut(data, 2)
    monkeypatch.setattr(demux, "MAX_PIECE_BOXES", 2)
    with pytest.raises(MediaProbeError, match="too many boxes"):
        cut(box(b"free") * 3, 2)
    monkeypatch.setattr(demux, "MAX_PIECE_BOXES", 256)
    monkeypatch.setattr(demux, "MAX_FRAGMENT_BOX_BYTES", 1024 * 1024)
    with pytest.raises(MediaProbeError, match="styp box is too large"):
        cut(box(b"styp", bytes(5000)), 2)
    monkeypatch.setattr(demux, "MAX_PIECE_HEADER_BYTES", 30)
    with pytest.raises(MediaProbeError, match="too many fragment boxes"):
        cut(box(b"styp", bytes(24)) * 2 + box(b"free"), 2)


# --------------------------------------------------------------------------
# with FFmpeg: a copy run of video and two audio streams, as one HLS output


def _ffmpeg(tools: MediaTools, *arguments: str) -> None:
    subprocess.run(  # noqa: S603 - the test's own FFmpeg arguments
        [tools.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *arguments],
        check=True,
        timeout=120,
    )


def _packets(tools: MediaTools, path: Path) -> list[tuple[str, int]]:
    result = subprocess.run(  # noqa: S603 - the test's own FFprobe arguments
        [tools.ffprobe, "-v", "error", "-count_packets", "-show_entries",
         "stream=codec_type,nb_read_packets", "-of", "json", str(path)],
        check=True, capture_output=True, timeout=120,
    )  # fmt: skip
    streams = json.loads(result.stdout)["streams"]
    return [(stream["codec_type"], int(stream["nb_read_packets"])) for stream in streams]


def _reader(fd: int) -> Callable[[int, int], bytes]:
    return lambda offset, length: os.pread(fd, length, offset)


def test_tracks_of_ffmpeg_pieces(media_tools: MediaTools, tmp_path: Path) -> None:
    source = tmp_path / "source.mp4"
    _ffmpeg(
        media_tools,
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=6",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=6:sample_rate=48000",
        "-f", "lavfi", "-i", "sine=frequency=660:duration=6:sample_rate=44100",
        "-map", "0", "-map", "1", "-map", "2", "-c:v", "libx264", "-g", "25",
        "-c:a", "aac", "-b:a", "64k", str(source),
    )  # fmt: skip
    out = tmp_path / "run"
    out.mkdir()
    # As a copy run writes it: one fragment per keyframe, absolute times.
    _ffmpeg(
        media_tools,
        "-copyts", "-start_at_zero", "-i", str(source),
        "-map", "0:0", "-c:v", "copy", "-map", "0:1", "-c:a:0", "copy",
        "-map", "0:2", "-c:a:1", "aac", "-ar:a:1", "48000",
        "-f", "hls", "-hls_time", "0.001", "-hls_list_size", "0",
        "-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", "init.mp4",
        "-hls_segment_filename", str(out / "gop_%06d.m4s"),
        "-hls_segment_options", "movflags=+frag_discont",
        "-hls_flags", "independent_segments+temp_file", "-output_ts_offset", "1",
        str(out / "index.m3u8"),
    )  # fmt: skip
    pieces = sorted(out.glob("gop_*.m4s"))
    assert len(pieces) == 6
    whole_init = (out / "init.mp4").read_bytes()
    assert init_tracks(whole_init) == ((1, b"vide"), (2, b"soun"), (3, b"soun"))
    whole = tmp_path / "whole.mp4"
    whole.write_bytes(whole_init + b"".join(path.read_bytes() for path in pieces))
    expected = _packets(media_tools, whole)
    assert [kind for kind, _ in expected] == ["video", "audio", "audio"]

    for position, (track, kind) in enumerate(init_tracks(whole_init)):
        one = track_init(whole_init, track)
        assert init_tracks(one) == ((track, kind),)
        assert len(codec_strings(one).codecs) == 1
        data = bytearray(one)
        for path in pieces:
            fd = os.open(path, os.O_RDONLY)
            try:
                size = os.fstat(fd).st_size
                parts = track_parts(_reader(fd), size, track)
                for part in parts:
                    data += (
                        part.data
                        if part.data is not None
                        else os.pread(fd, part.length, part.offset)
                    )
            finally:
                os.close(fd)
        single = tmp_path / f"track{track}.mp4"
        single.write_bytes(bytes(data))
        # Every packet of the track, and nothing else.
        assert _packets(media_tools, single) == [expected[position]]
        decoded = subprocess.run(  # noqa: S603 - the test's own FFmpeg arguments
            [media_tools.ffmpeg, "-v", "error", "-i", str(single), "-f", "null", "-"],
            check=True, capture_output=True, timeout=120,
        )  # fmt: skip
        assert decoded.stderr == b""
