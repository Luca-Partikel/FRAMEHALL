"""Stream files in the transcode cache: runs, pieces, the init segment, waiting."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from framehall.media import (
    HLS_INIT_SEGMENT,
    GopStart,
    HlsOptions,
    KeyframeIndex,
    MediaPathError,
    PieceKind,
    RunStart,
    SegmentNotReadyError,
    StreamLayout,
    fixed_segment_plan,
    keyframe_segment_plan,
    open_piece,
)
from tests.media.test_fmp4 import audio_entry, box, esds, init, visual_entry

KEYFRAMES = (0.0, 3.2, 5.98, 7.0, 13.0, 25.0, 25.5, 27.0, 29.0)
INIT = init(
    visual_entry(b"avc1", box(b"avcC", bytes([1, 0x64, 0x00, 0x28, 0xFF]))),
    audio_entry(b"mp4a", esds(0x40, bytes([0x11, 0x90]))),
)


@pytest.fixture
def gop_stream(tmp_path: Path) -> StreamLayout:
    directory = tmp_path / "stream"
    directory.mkdir()
    return StreamLayout(directory, PieceKind.GOP)


def write_run(layout: StreamLayout, run: RunStart, pieces: range, *, init: bytes = INIT) -> None:
    directory = layout.run_directory(run)
    directory.mkdir(exist_ok=True)
    (directory / HLS_INIT_SEGMENT).write_bytes(init)
    for piece in pieces:
        (directory / layout.piece_name(piece)).write_bytes(
            f"run {run.number} piece {piece}".encode()
        )


def test_runs_of_copied_video_start_one_keyframe_early() -> None:
    assert RunStart.for_piece(0, 0, PieceKind.GOP) == RunStart(number=0, first=0, valid_from=0)
    assert RunStart.for_piece(2, 5, PieceKind.GOP) == RunStart(number=2, first=4, valid_from=5)
    assert RunStart.for_piece(1, 5, PieceKind.SEGMENT) == RunStart(number=1, first=5, valid_from=5)
    with pytest.raises(ValueError, match="valid_from"):
        RunStart(number=0, first=3, valid_from=2)
    with pytest.raises(ValueError, match="non-negative"):
        RunStart(number=-1, first=0, valid_from=0)


def test_run_options() -> None:
    run = RunStart.for_piece(1, 4, PieceKind.GOP)
    assert run.hls_options(PieceKind.GOP, segment_seconds=6, keyframes=KEYFRAMES) == HlsOptions(
        segment_seconds=6, gop_start=GopStart(ordinal=3, seconds=7.0)
    )
    segment = RunStart.for_piece(1, 4, PieceKind.SEGMENT)
    assert segment.hls_options(PieceKind.SEGMENT, segment_seconds=6) == HlsOptions(
        segment_seconds=6, start_segment=4
    )
    with pytest.raises(ValueError, match="keyframe 9 does not exist"):
        RunStart(number=0, first=9, valid_from=9).hls_options(
            PieceKind.GOP, segment_seconds=6, keyframes=KEYFRAMES
        )


def test_layout_paths(gop_stream: StreamLayout) -> None:
    run = RunStart(number=3, first=4, valid_from=5)
    assert gop_stream.init_path == gop_stream.directory / "init.mp4"
    assert gop_stream.run_directory(run) == gop_stream.directory / "run_0003"
    assert gop_stream.piece_path(run, 12) == gop_stream.directory / "run_0003" / "gop_000012.m4s"
    encoded = StreamLayout(gop_stream.directory, PieceKind.SEGMENT)
    assert encoded.piece_name(12) == "segment_00012.m4s"
    with pytest.raises(ValueError, match="absolute"):
        StreamLayout(Path("stream"), PieceKind.GOP)


def test_segments_are_made_of_keyframe_pieces(gop_stream: StreamLayout) -> None:
    index = KeyframeIndex(stream_index=0, times=KEYFRAMES)
    plan = keyframe_segment_plan(index, end=32.0, segment_seconds=6)
    assert plan.starts == (0.0, 7.0, 13.0, 25.0, 25.5)
    pieces = [gop_stream.segment_pieces(plan, n, KEYFRAMES) for n in range(plan.count)]
    assert pieces == [range(0, 3), range(3, 4), range(4, 5), range(5, 6), range(6, 9)]
    with pytest.raises(ValueError, match="not in the plan"):
        gop_stream.segment_pieces(plan, 5, KEYFRAMES)
    with pytest.raises(ValueError, match="other keyframes"):
        gop_stream.segment_pieces(plan, 1, (0.0, 6.5, 13.0))
    encoded = StreamLayout(gop_stream.directory, PieceKind.SEGMENT)
    assert encoded.segment_pieces(fixed_segment_plan(20.0, 6), 2) == range(2, 3)


def test_pieces_come_from_the_oldest_run_that_may_serve_them(gop_stream: StreamLayout) -> None:
    first = RunStart.for_piece(0, 0, PieceKind.GOP)
    restart = RunStart.for_piece(1, 5, PieceKind.GOP)
    write_run(gop_stream, first, range(0, 3))
    write_run(gop_stream, restart, range(4, 8))
    runs = [restart, first]
    assert gop_stream.find_piece(runs, 2) == gop_stream.piece_path(first, 2)
    # Piece 4 is the restarted run's warm-up piece: never served.
    assert gop_stream.find_piece(runs, 4) is None
    assert gop_stream.find_piece(runs, 5) == gop_stream.piece_path(restart, 5)
    # Once the first run has written a piece too, its file is used.
    write_run(gop_stream, first, range(3, 6))
    assert gop_stream.find_piece(runs, 4) == gop_stream.piece_path(first, 4)
    assert gop_stream.find_piece(runs, 5) == gop_stream.piece_path(first, 5)
    assert gop_stream.find_piece(runs, 9) is None


def test_pieces_being_written_or_linked_are_not_found(
    gop_stream: StreamLayout, tmp_path: Path
) -> None:
    run = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, run, range(0))
    directory = gop_stream.run_directory(run)
    (directory / "gop_000000.m4s.tmp").write_bytes(b"partial")
    outside = tmp_path / "outside"
    outside.write_bytes(b"secret")
    (directory / "gop_000001.m4s").symlink_to(outside)
    assert gop_stream.find_piece([run], 0) is None
    assert gop_stream.find_piece([run], 1) is None


def test_init_is_published_once_a_piece_exists(gop_stream: StreamLayout) -> None:
    first = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, first, range(0))
    assert not gop_stream.publish_init(first)  # FFmpeg may still be writing it
    write_run(gop_stream, first, range(0, 1))
    assert gop_stream.publish_init(first)
    assert gop_stream.init_path.read_bytes() == INIT
    # A later run never replaces it, and FFmpeg rewriting the run's own file
    # does not change the published one (a copy, not a link).
    restart = RunStart.for_piece(1, 5, PieceKind.GOP)
    write_run(gop_stream, restart, range(4, 5), init=INIT + box(b"free"))
    assert gop_stream.publish_init(restart)
    (gop_stream.run_directory(first) / HLS_INIT_SEGMENT).write_bytes(b"changed")
    assert gop_stream.init_path.read_bytes() == INIT
    assert sorted(path.name for path in gop_stream.directory.iterdir()) == [
        "init.mp4",
        "run_0000",
        "run_0001",
    ]


def test_damaged_init_is_not_published(gop_stream: StreamLayout) -> None:
    run = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, run, range(0, 1), init=INIT[:-10])
    assert not gop_stream.publish_init(run)
    assert not gop_stream.init_path.exists()


async def test_waiting_for_pieces(gop_stream: StreamLayout) -> None:
    run = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, run, range(0, 2))

    async def write_later() -> None:
        await asyncio.sleep(0.15)
        write_run(gop_stream, run, range(2, 4))

    writer = asyncio.create_task(write_later())
    paths = await gop_stream.wait_for_pieces(lambda: [run], range(1, 4), max_wait=5)
    await writer
    assert paths == [gop_stream.piece_path(run, piece) for piece in range(1, 4)]


async def test_waiting_ends_without_a_running_writer(gop_stream: StreamLayout) -> None:
    run = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, run, range(0, 2))
    with pytest.raises(SegmentNotReadyError, match=r"piece 2 of the stream was not written$"):
        await gop_stream.wait_for_pieces(
            lambda: [run], range(1, 3), max_wait=5, running=lambda: False
        )
    with pytest.raises(SegmentNotReadyError, match=r"not written in 0\.2 s"):
        await gop_stream.wait_for_pieces(lambda: [run], range(1, 3), max_wait=0.2)


async def test_a_piece_finished_as_the_run_ends_is_found(gop_stream: StreamLayout) -> None:
    run = RunStart.for_piece(0, 0, PieceKind.GOP)
    write_run(gop_stream, run, range(0, 1))
    calls = 0

    def running() -> bool:
        nonlocal calls
        calls += 1
        write_run(gop_stream, run, range(1, 2))  # the last piece, then the run ends
        return False

    paths = await gop_stream.wait_for_pieces(
        lambda: [run], range(0, 2), max_wait=5, running=running
    )
    assert len(paths) == 2
    assert calls == 1


def test_open_piece(tmp_path: Path) -> None:
    piece = tmp_path / "gop_000000.m4s"
    piece.write_bytes(b"data")
    with open_piece(piece) as file:
        assert file.size == 4
        assert os.pread(file.fd, 4, 0) == b"data"
    link = tmp_path / "link.m4s"
    link.symlink_to(piece)
    fifo = tmp_path / "fifo.m4s"
    os.mkfifo(fifo)
    for path in (link, fifo, tmp_path / "missing.m4s"):
        with pytest.raises(MediaPathError):
            open_piece(path)


def test_runs_are_recorded_for_the_api(gop_stream: StreamLayout) -> None:
    assert gop_stream.runs() == []
    first = gop_stream.create_run(0)
    assert first == RunStart(number=0, first=0, valid_from=0)
    # A directory left without a record (worker stopped before writing it)
    # is skipped, and its number is not reused.
    (gop_stream.directory / "run_0001").mkdir()
    restart = gop_stream.create_run(5)
    assert restart == RunStart(number=2, first=4, valid_from=5)
    assert gop_stream.runs() == [first, restart]
    assert (gop_stream.run_directory(restart) / "run.json").is_file()
    assert not list(gop_stream.run_directory(restart).glob(".*"))


def test_damaged_run_records_are_ignored(gop_stream: StreamLayout, tmp_path: Path) -> None:
    gop_stream.create_run(0)
    records = {
        "run_0001": '{"number": 1, "first": 3}',
        "run_0002": "not json",
        "run_0003": '{"number": 7, "first": 0, "valid_from": 0}',  # wrong directory
        "run_0004": '{"number": 4, "first": 5, "valid_from": 4}',  # invalid
        "run_0005": '{"number": 5, "first": 0, "valid_from": 0}' + " " * 5000,
        "other": '{"number": 0, "first": 0, "valid_from": 0}',
    }
    for name, text in records.items():
        (gop_stream.directory / name).mkdir()
        (gop_stream.directory / name / "run.json").write_text(text, encoding="utf-8")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "run.json").write_text('{"number": 6, "first": 0, "valid_from": 0}')
    (gop_stream.directory / "run_0006").symlink_to(outside, target_is_directory=True)
    assert [run.number for run in gop_stream.runs()] == [0]
    assert StreamLayout(gop_stream.directory / "missing", PieceKind.GOP).runs() == []


async def test_waiting_follows_new_runs(gop_stream: StreamLayout) -> None:
    gop_stream.create_run(0)

    async def seek_later() -> None:
        await asyncio.sleep(0.15)
        run = gop_stream.create_run(6)
        write_run(gop_stream, run, range(5, 8))

    seeker = asyncio.create_task(seek_later())
    paths = await gop_stream.wait_for_pieces(gop_stream.runs, range(6, 8), max_wait=5)
    await seeker
    assert [path.parent.name for path in paths] == ["run_0001", "run_0001"]
