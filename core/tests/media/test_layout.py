"""Stream files in the transcode cache: runs, pieces, the init segment, waiting."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from collections.abc import Sequence
from pathlib import Path

import pytest

from framehall.media import (
    HLS_INIT_SEGMENT,
    MAX_INIT_SEGMENT_BYTES,
    MAX_PIECES_PER_SEGMENT,
    MAX_RUNS,
    GopStart,
    HlsOptions,
    KeyframeIndex,
    MediaError,
    MediaPathError,
    OpenMediaFile,
    PieceKind,
    RunStart,
    SegmentNotReadyError,
    StreamLayout,
    densest_segment,
    fixed_segment_plan,
    keyframe_segment_plan,
    open_piece,
)
from framehall.media import layout as layout_module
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


def names(files: Sequence[OpenMediaFile]) -> list[str]:
    """``run/piece`` of each file, after closing them."""
    for file in files:
        file.close()
    return [f"{file.path.parent.name}/{file.path.name}" for file in files]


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
    with pytest.raises(ValueError, match=r"'\.\.'"):
        StreamLayout(gop_stream.directory / ".." / "other", PieceKind.GOP)
    root = gop_stream.directory.parent
    assert StreamLayout(gop_stream.directory, PieceKind.GOP, root=root).root == root
    for outside in (root, root.parent / "elsewhere"):
        with pytest.raises(ValueError, match="not inside the transcode cache"):
            StreamLayout(outside, PieceKind.GOP, root=root)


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
    assert gop_stream.find_piece(runs, 2) == first
    # Piece 4 is the restarted run's warm-up piece: never served.
    assert gop_stream.find_piece(runs, 4) is None
    assert gop_stream.find_piece(runs, 5) == restart
    # Once the first run has written a piece too, its file is used.
    write_run(gop_stream, first, range(3, 6))
    assert gop_stream.find_piece(runs, 4) == first
    assert gop_stream.find_piece(runs, 5) == first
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
    run = gop_stream.create_run(0)
    write_run(gop_stream, run, range(0, 2))

    async def write_later() -> None:
        await asyncio.sleep(0.15)
        write_run(gop_stream, run, range(2, 4))

    writer = asyncio.create_task(write_later())
    files = await gop_stream.wait_for_pieces(range(1, 4), max_wait=5)
    await writer
    assert [file.path for file in files] == [gop_stream.piece_path(run, n) for n in range(1, 4)]
    assert [os.pread(file.fd, 32, 0) for file in files] == [
        f"run 0 piece {n}".encode() for n in range(1, 4)
    ]
    assert names(files) == [
        "run_0000/gop_000001.m4s",
        "run_0000/gop_000002.m4s",
        "run_0000/gop_000003.m4s",
    ]


async def test_waiting_ends_without_a_running_writer(gop_stream: StreamLayout) -> None:
    run = gop_stream.create_run(0)
    write_run(gop_stream, run, range(0, 2))
    with pytest.raises(SegmentNotReadyError, match=r"piece 2 of the stream was not written$"):
        await gop_stream.wait_for_pieces(range(1, 3), max_wait=5, running=lambda: False)
    with pytest.raises(SegmentNotReadyError, match=r"not written in 0\.2 s"):
        await gop_stream.wait_for_pieces(range(1, 3), max_wait=0.2)


async def test_a_piece_finished_as_the_run_ends_is_found(gop_stream: StreamLayout) -> None:
    run = gop_stream.create_run(0)
    write_run(gop_stream, run, range(0, 1))
    calls = 0

    def running() -> bool:
        nonlocal calls
        calls += 1
        write_run(gop_stream, run, range(1, 2))  # the last piece, then the run ends
        return False

    files = await gop_stream.wait_for_pieces(range(0, 2), max_wait=5, running=running)
    assert names(files) == ["run_0000/gop_000000.m4s", "run_0000/gop_000001.m4s"]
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
    files = await gop_stream.wait_for_pieces(range(6, 8), max_wait=5)
    await seeker
    assert names(files) == ["run_0001/gop_000006.m4s", "run_0001/gop_000007.m4s"]


def test_run_records_hold_whole_numbers_only(gop_stream: StreamLayout) -> None:
    records = {
        "run_0001": '{"number": 1e999, "first": 0, "valid_from": 0}',
        "run_0002": '{"number": 2, "first": true, "valid_from": 1}',
        "run_0003": '{"number": 3, "first": "0", "valid_from": 0}',
        "run_0004": '{"number": 4.0, "first": 0, "valid_from": 0}',
        "run_00005": '{"number": 5, "first": 0, "valid_from": 0}',  # not the run's name
        "run_0006": '{"number": 6, "first": 0, "valid_from": 0}',
    }
    for name, text in records.items():
        (gop_stream.directory / name).mkdir()
        (gop_stream.directory / name / "run.json").write_text(text, encoding="utf-8")
    assert gop_stream.runs() == [RunStart(number=6, first=0, valid_from=0)]
    record = gop_stream.run_directory(gop_stream.create_run(0)) / "run.json"
    assert stat.S_IMODE(record.stat().st_mode) == 0o600


def two_streams(tmp_path: Path) -> tuple[StreamLayout, StreamLayout, list[RunStart]]:
    """Stream ``a`` and ``b``, each with run 0 that wrote pieces 0 to 3."""
    layouts = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        layout = StreamLayout(tmp_path / name, PieceKind.GOP, root=tmp_path)
        write_run(layout, layout.create_run(0), range(0, 4))
        layouts.append(layout)
    runs = layouts[0].runs()
    assert runs == [RunStart(number=0, first=0, valid_from=0)]
    return layouts[0], layouts[1], runs


def swap_for_link(path: Path, target: Path) -> None:
    path.rename(path.with_name(path.name + ".old"))
    path.symlink_to(target, target_is_directory=target.is_dir())


def test_a_run_replaced_by_a_link_after_listing_is_not_followed(tmp_path: Path) -> None:
    a, b, runs = two_streams(tmp_path)
    assert a.find_piece(runs, 3) == runs[0]
    swap_for_link(a.run_directory(runs[0]), b.run_directory(runs[0]))
    assert a.find_piece(runs, 3) is None
    assert a.runs() == []
    assert a.open_pieces(range(0, 4)) == 0
    assert not a.publish_init(runs[0])


def test_a_run_replaced_while_opening_pieces_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, runs = two_streams(tmp_path)
    listed = layout_module._OpenStream.runs

    def list_then_swap(stream: layout_module._OpenStream) -> list[RunStart]:
        found = listed(stream)
        swap_for_link(a.run_directory(runs[0]), b.run_directory(runs[0]))
        return found

    monkeypatch.setattr(layout_module._OpenStream, "runs", list_then_swap)
    found = a.open_pieces(range(2, 4))
    assert not isinstance(found, int)
    # The files come from the directory that was listed, never through the link.
    moved = a.directory / "run_0000.old"
    expected = [(moved / a.piece_name(n)).stat().st_ino for n in range(2, 4)]
    assert [os.fstat(file.fd).st_ino for file in found] == expected
    names(found)


def test_a_run_replaced_after_opening_keeps_serving_its_own_files(tmp_path: Path) -> None:
    a, b, runs = two_streams(tmp_path)
    found = a.open_pieces(range(2, 4))
    assert not isinstance(found, int)
    swap_for_link(a.run_directory(runs[0]), b.run_directory(runs[0]))
    assert [os.pread(file.fd, 32, 0) for file in found] == [b"run 0 piece 2", b"run 0 piece 3"]
    names(found)


def test_linked_streams_and_init_segments_are_not_followed(tmp_path: Path) -> None:
    a, b, runs = two_streams(tmp_path)
    assert b.publish_init(runs[0])
    (a.directory / HLS_INIT_SEGMENT).symlink_to(b.init_path)
    with pytest.raises(MediaPathError):
        a.open_init()
    with b.open_init() as file:
        assert os.pread(file.fd, len(INIT) + 1, 0) == INIT
    linked = tmp_path / "linked"
    linked.symlink_to(b.directory, target_is_directory=True)
    stream = StreamLayout(linked, PieceKind.GOP)
    assert stream.runs() == []
    assert stream.open_pieces(range(0, 1)) == 0
    assert not stream.publish_init(runs[0])
    with pytest.raises(MediaPathError):
        stream.open_init()


def test_no_link_is_followed_below_the_transcode_cache(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    (cache / "session" / "video").mkdir(parents=True)
    real = StreamLayout(cache / "session" / "video", PieceKind.GOP, root=cache)
    write_run(real, real.create_run(0), range(0, 1))
    (cache / "elsewhere").symlink_to(cache / "session", target_is_directory=True)
    through_link = cache / "elsewhere" / "video"
    assert StreamLayout(through_link, PieceKind.GOP, root=cache).runs() == []
    # Without the cache only the stream directory itself is checked.
    assert len(StreamLayout(through_link, PieceKind.GOP).runs()) == 1


def test_an_oversized_init_is_refused_before_it_is_read(
    gop_stream: StreamLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = gop_stream.create_run(0)
    write_run(gop_stream, run, range(0, 1))
    with (gop_stream.run_directory(run) / HLS_INIT_SEGMENT).open("r+b") as handle:
        handle.truncate(512 * 1024 * 1024)  # sparse: no disk space used
    reads: list[int] = []
    pread = os.pread

    def counting_pread(fd: int, length: int, offset: int) -> bytes:
        reads.append(length)
        return pread(fd, length, offset)

    monkeypatch.setattr(os, "pread", counting_pread)
    assert not gop_stream.publish_init(run)
    assert all(length <= MAX_INIT_SEGMENT_BYTES for length in reads)
    assert not gop_stream.init_path.exists()


def test_a_stream_keeps_a_bounded_number_of_runs(gop_stream: StreamLayout, tmp_path: Path) -> None:
    runs = [gop_stream.create_run(piece) for piece in range(MAX_RUNS)]
    with pytest.raises(MediaError, match="the most it keeps"):
        gop_stream.create_run(40)
    write_run(gop_stream, runs[0], range(0, 3))
    files = gop_stream.open_pieces(range(1, 3))
    assert not isinstance(files, int)
    gop_stream.remove_run(runs[0])
    gop_stream.remove_run(runs[0])  # already gone
    assert gop_stream.runs() == runs[1:]
    # Open pieces of a removed run stay readable until they are closed.
    assert [os.pread(file.fd, 32, 0) for file in files] == [b"run 0 piece 1", b"run 0 piece 2"]
    names(files)
    assert gop_stream.create_run(40) == RunStart(number=MAX_RUNS, first=39, valid_from=40)
    assert sorted(path.name for path in gop_stream.directory.iterdir())[0] == "run_0001"
    # A linked run directory is unlinked, never followed.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.m4s").write_bytes(b"keep")
    link = gop_stream.run_directory(runs[1])
    swap_for_link(link, outside)
    gop_stream.remove_run(runs[1])
    assert not link.exists()
    assert (outside / "keep.m4s").read_bytes() == b"keep"


def test_lookups_read_only_the_newest_runs(gop_stream: StreamLayout) -> None:
    for number in range(MAX_RUNS + 3):
        directory = gop_stream.directory / f"run_{number:04d}"
        directory.mkdir()
        record = {"number": number, "first": 0, "valid_from": 0}
        (directory / "run.json").write_text(json.dumps(record), encoding="utf-8")
    assert [run.number for run in gop_stream.runs()] == list(range(3, MAX_RUNS + 3))


def test_how_far_a_run_has_come(gop_stream: StreamLayout) -> None:
    run = gop_stream.create_run(5)
    assert gop_stream.last_piece(run, 100) is None
    write_run(gop_stream, run, range(4, 6))
    assert gop_stream.last_piece(run, 100) == 5
    write_run(gop_stream, run, range(6, 61))
    assert gop_stream.last_piece(run, 100) == 60
    assert gop_stream.last_piece(run, 30) == 29
    assert StreamLayout(gop_stream.directory / "gone", PieceKind.GOP).last_piece(run, 9) is None


def test_the_first_missing_piece(gop_stream: StreamLayout) -> None:
    run = gop_stream.create_run(0)
    assert gop_stream.first_missing(range(0, 3)) == 0
    write_run(gop_stream, run, range(0, 2))
    assert gop_stream.first_missing(range(0, 3)) == 2
    assert gop_stream.first_missing(range(1, 2)) is None
    assert (
        StreamLayout(gop_stream.directory / "gone", PieceKind.GOP).first_missing(range(4, 6)) == 4
    )


def test_the_densest_segment_of_a_plan() -> None:
    index = KeyframeIndex(stream_index=0, times=KEYFRAMES)
    plan = keyframe_segment_plan(index, end=32.0, segment_seconds=6)
    assert densest_segment(plan, KEYFRAMES) == 3  # 25.5, 27 and 29
    every_frame = tuple(n / 25 for n in range(25 * 20))
    dense = keyframe_segment_plan(
        KeyframeIndex(stream_index=0, times=every_frame), end=20.0, segment_seconds=6
    )
    assert densest_segment(dense, every_frame) == 150 > MAX_PIECES_PER_SEGMENT
