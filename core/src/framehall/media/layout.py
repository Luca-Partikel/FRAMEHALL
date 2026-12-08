"""Files of one HLS stream in the transcode cache, and which run wrote what (M8).

A stream (one rendition of a playback session) has its own directory in the
transcode cache. The transcode worker runs FFmpeg there; the API only reads.
Every FFmpeg run writes into its own subdirectory, so a run started after a
seek never touches the files of an earlier one::

    <stream>/init.mp4                  published once, served for every segment
    <stream>/run_0000/run.json         where the run starts (written before FFmpeg)
    <stream>/run_0000/index.m3u8       FFmpeg's own playlist (never served)
    <stream>/run_0000/init.mp4
    <stream>/run_0000/gop_000000.m4s   copied video: one piece per keyframe
    <stream>/run_0001/segment_00012.m4s
                                       encoded video: one piece per segment

FFmpeg writes every piece as ``<name>.tmp`` and renames it when it is complete
(``-hls_flags temp_file``), so a piece that exists is complete. The worker
creates a run with :meth:`StreamLayout.create_run`; the API finds the runs
with :meth:`StreamLayout.runs`, so no database row has to follow them.

**Copied video** can only be cut at keyframes, and a segment of the
full-length playlist (:func:`~framehall.media.segments.keyframe_segment_plan`)
must hold the same frames whichever run wrote it. Runs therefore write one
piece per keyframe (:class:`~framehall.media.commands.GopStart`), numbered by
keyframe, and a segment is served as its pieces joined. The first piece of a
run that starts after a seek lacks the audio packets stored before its
keyframe, so such a run starts one keyframe early and its first piece is
never served (:attr:`RunStart.valid_from`). From the second piece on, a
restarted run writes the same packets as the first run: identical for MP4
sources, within one millisecond for Matroska, whose timestamps are whole
milliseconds.

**Encoded video** has a forced keyframe at every segment start, so a run can
start at any segment and its first segment is valid.

Whoever writes into a stream directory (FFmpeg, which parses hostile media)
must not be able to make a reader follow a link out of it. Every lookup
therefore opens the stream directory, then each run directory and each file
relative to the descriptor of the directory above it, never following a
link (``O_NOFOLLOW``, ``dir_fd``). Give ``root`` (the transcode cache) to
cover every directory between it and the stream as well.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import json
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from framehall.media.commands import (
    HLS_INIT_SEGMENT,
    GopStart,
    HlsOptions,
    hls_gop_name,
    hls_segment_name,
)
from framehall.media.errors import MediaError, MediaPathError, SegmentNotReadyError
from framehall.media.files import OpenMediaFile
from framehall.media.fmp4 import MAX_INIT_SEGMENT_BYTES, codec_strings
from framehall.media.segments import SegmentPlan

__all__ = [
    "MAX_PIECES_PER_SEGMENT",
    "MAX_RUNS",
    "PieceKind",
    "RunStart",
    "StreamLayout",
    "densest_segment",
    "open_piece",
    "segment_pieces",
]

MAX_RUNS = 8
"""Most runs a stream keeps: the worker removes one before it starts another.

Every lookup reads the records of all runs, so their number bounds the work
of each poll.
"""

MAX_PIECES_PER_SEGMENT = 64
"""Most keyframe pieces one segment of copied video may join.

A segment is served as its pieces, one open file each. A file whose
keyframes are closer together (see :func:`densest_segment`) is transcoded
instead (``decide_playback(..., copy_video=False)``).
"""

# Keyframe times and plan starts come from the same FFprobe output; allow
# for its last printed digit.
_TIME_TOLERANCE = 2e-6
_OPEN_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW
_POLL_SECONDS = 0.1
_RUN_FILE = "run.json"
_RUN_DIRECTORY = re.compile(r"run_(\d{4,})")
_PIECE_FILE = re.compile(r"(?:gop|segment)_\d+\.m4s")
_MAX_RUN_FILE_BYTES = 4096
# A stream directory holds the runs, init.mp4 and a temporary file or two.
_MAX_STREAM_ENTRIES = 64


class PieceKind(StrEnum):
    """What one file written by FFmpeg holds."""

    GOP = "gop"
    """Copied video: everything from one keyframe to the next."""
    SEGMENT = "segment"
    """Encoded video, or audio only: one whole segment."""


@dataclass(frozen=True, slots=True)
class RunStart:
    """Where one FFmpeg run of a stream starts, and from which piece on it counts."""

    number: int
    """Run number within the stream; names its directory."""
    first: int
    """First piece the run writes (keyframe ordinal or segment number)."""
    valid_from: int
    """First piece of the run that may be served."""

    def __post_init__(self) -> None:
        if self.number < 0 or self.first < 0 or self.valid_from < self.first:
            msg = "run numbers and pieces are non-negative, valid_from is not before first"
            raise ValueError(msg)

    @classmethod
    def for_piece(cls, number: int, piece: int, kind: PieceKind) -> RunStart:
        """The run to start so that ``piece`` is written and may be served."""
        if kind is PieceKind.GOP and piece > 0:
            # One keyframe early: the first piece of a run is incomplete.
            return cls(number=number, first=piece - 1, valid_from=piece)
        return cls(number=number, first=piece, valid_from=piece)

    def hls_options(
        self, kind: PieceKind, *, segment_seconds: int, keyframes: Sequence[float] = ()
    ) -> HlsOptions:
        """Options for :func:`~framehall.media.commands.build_hls_command` of this run.

        ``keyframes`` are the stream's keyframe times (needed for GOP pieces).
        """
        if kind is PieceKind.SEGMENT:
            return HlsOptions(segment_seconds=segment_seconds, start_segment=self.first)
        if self.first >= len(keyframes):
            msg = f"keyframe {self.first} does not exist"
            raise ValueError(msg)
        start = GopStart(ordinal=self.first, seconds=keyframes[self.first])
        return HlsOptions(segment_seconds=segment_seconds, gop_start=start)


class StreamLayout:
    """Paths of one stream in the transcode cache, and lookups across its runs.

    ``root`` is the transcode cache the stream lives in: when given, every
    directory from it down to the stream is opened without following links.
    Without it only the stream directory itself is.
    """

    def __init__(self, directory: Path, kind: PieceKind, *, root: Path | None = None) -> None:
        if not directory.is_absolute():
            msg = f"stream directory must be absolute: {directory}"
            raise ValueError(msg)
        if ".." in directory.parts:
            msg = f"stream directory must not contain '..': {directory}"
            raise ValueError(msg)
        if root is not None and (
            not root.is_absolute() or directory == root or not directory.is_relative_to(root)
        ):
            msg = f"stream directory {directory} is not inside the transcode cache {root}"
            raise ValueError(msg)
        self.directory = directory
        self.kind = kind
        self.root = root

    @property
    def init_path(self) -> Path:
        """The init segment served with every segment of the stream."""
        return self.directory / HLS_INIT_SEGMENT

    def run_directory(self, run: RunStart) -> Path:
        return self.directory / _run_name(run.number)

    def create_run(self, piece: int) -> RunStart:
        """Create the directory of a new run that makes ``piece`` servable.

        Worker side, before FFmpeg starts: the run gets the next free number
        and its ``run.json``, written atomically. Raises :class:`MediaError`
        when the stream has :data:`MAX_RUNS` runs already (remove one with
        :meth:`remove_run`) and :class:`OSError` when the stream directory
        cannot be opened.
        """
        with self._open() as stream:
            existing = stream.runs()
            if len(existing) >= MAX_RUNS:
                msg = f"the stream has {len(existing)} runs, the most it keeps"
                raise MediaError(msg)
            number = max((run.number for run in existing), default=-1) + 1
            while True:
                run = RunStart.for_piece(number, piece, self.kind)
                try:
                    os.mkdir(_run_name(number), dir_fd=stream.fd)
                except FileExistsError:  # a directory without run.json, or a race
                    number += 1
                    continue
                break
            run_fd = stream.run_fd(run.number)
            if run_fd is None:
                msg = f"run directory {_run_name(run.number)} cannot be opened"
                raise MediaPathError(msg)
            record = {"number": run.number, "first": run.first, "valid_from": run.valid_from}
            _write_new(run_fd, f".{_RUN_FILE}.tmp", json.dumps(record).encode())
            os.replace(f".{_RUN_FILE}.tmp", _RUN_FILE, src_dir_fd=run_fd, dst_dir_fd=run_fd)
        return run

    def runs(self) -> list[RunStart]:
        """The runs of the stream, by number; directories without a valid record are left out.

        At most the :data:`MAX_RUNS` newest run directories are read.
        """
        try:
            with self._open() as stream:
                return stream.runs()
        except OSError:  # no stream directory (yet), or not one that may be read
            return []

    def remove_run(self, run: RunStart) -> None:
        """Delete a run directory and its pieces (worker side).

        Files of the run that are open stay readable until they are closed.
        Nothing is followed: the directory is opened without following links
        and removed through descriptors.
        """
        with self._open() as stream:
            name = _run_name(run.number)
            # Rename first, so readers never see a half-removed run.
            removed = f".removed_{name}_{secrets.token_hex(4)}"
            try:
                os.rename(name, removed, src_dir_fd=stream.fd, dst_dir_fd=stream.fd)
            except FileNotFoundError:
                return
            if not stat.S_ISDIR(os.stat(removed, dir_fd=stream.fd, follow_symlinks=False).st_mode):
                os.unlink(removed, dir_fd=stream.fd)
                return
            shutil.rmtree(removed, dir_fd=stream.fd)

    def piece_name(self, piece: int) -> str:
        return hls_gop_name(piece) if self.kind is PieceKind.GOP else hls_segment_name(piece)

    def piece_path(self, run: RunStart, piece: int) -> Path:
        return self.run_directory(run) / self.piece_name(piece)

    def segment_pieces(
        self, plan: SegmentPlan, segment: int, keyframes: Sequence[float] = ()
    ) -> range:
        """The pieces that make up ``segment`` of ``plan``, joined in this order.

        For GOP pieces ``keyframes`` are the keyframe times the plan was made
        from: a segment holds the keyframes from its start to the next one's.
        """
        return segment_pieces(self.kind, plan, segment, keyframes)

    def find_piece(self, runs: Sequence[RunStart], piece: int) -> RunStart | None:
        """The run whose complete file of ``piece`` is served (the oldest run first)."""
        try:
            with self._open() as stream:
                return stream.find(runs, piece, self.piece_name(piece))
        except OSError:
            return None

    def last_piece(self, run: RunStart, end: int) -> int | None:
        """The last piece ``run`` has written, looking at pieces before ``end``.

        FFmpeg writes the pieces of a run in order, so a binary search over
        ``run.first`` to ``end - 1`` tells how far the run has come. ``None``
        when it has written none of them.
        """
        try:
            stream = self._open()
        except OSError:
            return None
        with stream:
            low, high, found = run.first, end - 1, None
            while low <= high:
                middle = (low + high) // 2
                if stream.is_file(self.piece_name(middle), run.number):
                    found, low = middle, middle + 1
                else:
                    high = middle - 1
            return found

    def first_missing(self, pieces: range) -> int | None:
        """The first of ``pieces`` that no run may serve yet; ``None`` when all exist.

        Only looks, opens nothing: while waiting, poll from the piece that was
        missing last time and open the pieces once they all exist.
        """
        try:
            stream = self._open()
        except OSError:
            return pieces.start if pieces else None
        with stream:
            runs = stream.runs()
            for piece in pieces:
                if stream.find(runs, piece, self.piece_name(piece)) is None:
                    return piece
            return None

    def open_pieces(self, pieces: range) -> list[OpenMediaFile] | int:
        """Open the complete, servable files of ``pieces`` across the stream's runs.

        Returns the open files (the caller closes them, for example through
        :class:`~framehall.media.serving.JoinedFilesResponse`), or the first
        piece that has no file yet.
        """
        try:
            stream = self._open()
        except OSError:
            return pieces.start
        with stream:
            runs = stream.runs()
            files: list[OpenMediaFile] = []
            try:
                for piece in pieces:
                    name = self.piece_name(piece)
                    run = stream.find(runs, piece, name)
                    if run is None:
                        break
                    try:
                        files.append(stream.open(name, run.number))
                    except MediaPathError:  # replaced since it was found
                        break
                else:
                    return files
            except BaseException:
                _close_all(files)
                raise
            _close_all(files)
            return pieces[len(files)]

    def open_init(self) -> OpenMediaFile:
        """Open the stream's published init segment (raises :class:`MediaPathError`)."""
        try:
            stream = self._open()
        except OSError as exc:
            msg = "stream directory cannot be opened"
            raise MediaPathError(msg) from exc
        with stream:
            return stream.open(HLS_INIT_SEGMENT)

    def publish_init(self, run: RunStart) -> bool:
        """Publish ``run``'s init segment as the stream's, unless one is published.

        Worker side. FFmpeg writes the init segment before the first piece,
        so it is published only once a piece of the run exists, and only if
        it parses (at most :data:`~framehall.media.fmp4.MAX_INIT_SEGMENT_BYTES`).
        The bytes are copied, so the published file never changes. Returns
        whether the stream has an init segment now.
        """
        try:
            stream = self._open()
        except OSError:
            return False
        with stream:
            if stream.is_file(HLS_INIT_SEGMENT):
                return True
            if not stream.has_piece(run.number):
                return False
            try:
                with stream.open(HLS_INIT_SEGMENT, run.number) as file:
                    if file.size > MAX_INIT_SEGMENT_BYTES:
                        return False
                    data = os.pread(file.fd, file.size, 0)
                codec_strings(data)
            except MediaError:
                return False
            temporary = f".{HLS_INIT_SEGMENT}.{secrets.token_hex(8)}"
            _write_new(stream.fd, temporary, data)
            try:
                # Publish once: a link fails when another run published first.
                with contextlib.suppress(FileExistsError):
                    os.link(
                        temporary,
                        HLS_INIT_SEGMENT,
                        src_dir_fd=stream.fd,
                        dst_dir_fd=stream.fd,
                        follow_symlinks=False,
                    )
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=stream.fd)
            return True

    async def wait_for_pieces(
        self,
        pieces: range,
        *,
        max_wait: float,
        running: Callable[[], bool] = lambda: True,
    ) -> list[OpenMediaFile]:
        """Wait until every piece in ``pieces`` is complete and open them.

        Looks across the stream's runs on every poll, so a run started while
        waiting is found. ``running`` tells whether a run that will write the
        missing pieces is still going. Raises :class:`SegmentNotReadyError`
        after ``max_wait`` seconds or once nothing is running and a piece is
        still missing. The caller closes the returned files.
        """
        deadline = time.monotonic() + max_wait
        while True:
            found = self.open_pieces(pieces)
            if not isinstance(found, int):
                return found
            if not running():
                # The run may have finished the piece right before it ended.
                found = self.open_pieces(pieces)
                if not isinstance(found, int):
                    return found
                msg = f"piece {found} of the stream was not written"
                raise SegmentNotReadyError(msg)
            if time.monotonic() >= deadline:
                msg = f"piece {found} of the stream was not written in {max_wait:g} s"
                raise SegmentNotReadyError(msg)
            await asyncio.sleep(_POLL_SECONDS)

    def _open(self) -> _OpenStream:
        return _OpenStream(self.directory, _open_directory(self.directory, self.root))


class _OpenStream:
    """A stream directory and its run directories, opened without following links."""

    def __init__(self, directory: Path, fd: int) -> None:
        self.directory = directory
        self.fd = fd
        self._runs: dict[int, int | None] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for fd in self._runs.values():
            if fd is not None:
                os.close(fd)
        self._runs.clear()
        os.close(self.fd)

    def run_fd(self, number: int) -> int | None:
        """Descriptor of run ``number``'s directory, or ``None`` if it cannot be opened."""
        if number not in self._runs:
            try:
                self._runs[number] = os.open(_run_name(number), _DIRECTORY_FLAGS, dir_fd=self.fd)
            except OSError:
                self._runs[number] = None
        return self._runs[number]

    def runs(self) -> list[RunStart]:
        numbers: list[int] = []
        with os.scandir(self.fd) as entries:
            for index, entry in enumerate(entries):
                if index >= _MAX_STREAM_ENTRIES:
                    break
                match = _RUN_DIRECTORY.fullmatch(entry.name)
                if match is None or not entry.is_dir(follow_symlinks=False):
                    continue
                number = int(match.group(1))
                if entry.name == _run_name(number):
                    numbers.append(number)
        newest = sorted(numbers)[-MAX_RUNS:]
        return [run for number in newest if (run := self._read_run(number)) is not None]

    def is_file(self, name: str, run: int | None = None) -> bool:
        fd = self.fd if run is None else self.run_fd(run)
        if fd is None:
            return False
        try:
            return stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
        except OSError:
            return False

    def has_piece(self, run: int) -> bool:
        """Whether the run has written at least one complete piece."""
        fd = self.run_fd(run)
        if fd is None:
            return False
        with os.scandir(fd) as entries:
            return any(
                _PIECE_FILE.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
                for entry in entries
            )

    def find(self, runs: Sequence[RunStart], piece: int, name: str) -> RunStart | None:
        for run in sorted(runs, key=lambda item: item.number):
            if run.valid_from <= piece and self.is_file(name, run.number):
                return run
        return None

    def open(self, name: str, run: int | None = None) -> OpenMediaFile:
        if run is None:
            return _open_file(self.directory / name, dir_fd=self.fd)
        fd = self.run_fd(run)
        if fd is None:
            msg = f"stream run cannot be opened: {_run_name(run)}"
            raise MediaPathError(msg)
        return _open_file(self.directory / _run_name(run) / name, dir_fd=fd)

    def _read_run(self, number: int) -> RunStart | None:
        try:
            with self.open(_RUN_FILE, number) as file:
                if file.size > _MAX_RUN_FILE_BYTES:
                    return None
                data = json.loads(os.pread(file.fd, file.size, 0))
            values = [data["number"], data["first"], data["valid_from"]]
            # Whole numbers only: no floats (1e999), booleans or strings.
            if any(type(value) is not int for value in values):
                return None
            run = RunStart(number=values[0], first=values[1], valid_from=values[2])
        except (MediaError, ValueError, KeyError, TypeError):
            return None
        return run if run.number == number else None


def segment_pieces(
    kind: PieceKind, plan: SegmentPlan, segment: int, keyframes: Sequence[float] = ()
) -> range:
    """The pieces of ``kind`` that make up ``segment`` of ``plan``.

    See :meth:`StreamLayout.segment_pieces`.
    """
    if not 0 <= segment < plan.count:
        msg = f"segment {segment} is not in the plan"
        raise ValueError(msg)
    if kind is PieceKind.SEGMENT:
        return range(segment, segment + 1)
    first = _keyframe_at(keyframes, plan.starts[segment])
    if segment + 1 < plan.count:
        return range(first, _keyframe_at(keyframes, plan.starts[segment + 1]))
    return range(first, len(keyframes))


def densest_segment(plan: SegmentPlan, keyframes: Sequence[float]) -> int:
    """Most keyframe pieces in one segment of ``plan`` (copied video)."""
    return max(
        len(segment_pieces(PieceKind.GOP, plan, segment, keyframes))
        for segment in range(plan.count)
    )


def open_piece(path: Path) -> OpenMediaFile:
    """Open a file of the transcode cache for reading (no link, regular file only).

    Only the last component of ``path`` is checked for a link: open stream
    files through :class:`StreamLayout` instead, which covers the directories too.
    """
    return _open_file(path, dir_fd=None)


def _open_file(path: Path, *, dir_fd: int | None) -> OpenMediaFile:
    try:
        fd = os.open(path.name if dir_fd is not None else path, _OPEN_FLAGS, dir_fd=dir_fd)
    except OSError as exc:
        msg = f"stream file cannot be opened: {path.name}"
        raise MediaPathError(msg) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            msg = f"stream file is not a regular file: {path.name}"
            raise MediaPathError(msg)
    except BaseException:
        os.close(fd)
        raise
    return OpenMediaFile(fd=fd, path=path, size=info.st_size, mtime_ns=info.st_mtime_ns)


def _open_directory(directory: Path, root: Path | None) -> int:
    """Open ``directory``, following no link below ``root`` (or in its last component)."""
    base = root if root is not None else directory.parent
    fd = os.open(base, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY)
    try:
        for part in directory.relative_to(base).parts:
            next_fd = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
    except BaseException:
        os.close(fd)
        raise
    return fd


def _write_new(dir_fd: int, name: str, data: bytes) -> None:
    """Write a new file (mode 0600) in ``dir_fd``; fails if ``name`` exists."""
    fd = os.open(name, _WRITE_FLAGS, 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _close_all(files: Sequence[OpenMediaFile]) -> None:
    for file in files:
        file.close()


def _run_name(number: int) -> str:
    return f"run_{number:04d}"


def _keyframe_at(keyframes: Sequence[float], seconds: float) -> int:
    """Ordinal of the keyframe at ``seconds`` (a plan start is always a keyframe)."""
    index = bisect.bisect_left(keyframes, seconds - _TIME_TOLERANCE)
    if index == len(keyframes) or abs(keyframes[index] - seconds) > _TIME_TOLERANCE:
        msg = f"no keyframe at {seconds:.6f} s: the plan was made from other keyframes"
        raise ValueError(msg)
    return index
