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
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import json
import os
import re
import secrets
import stat
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from framehall.media.commands import (
    HLS_INIT_SEGMENT,
    GopStart,
    HlsOptions,
    hls_gop_name,
    hls_segment_name,
)
from framehall.media.errors import MediaError, MediaPathError, SegmentNotReadyError
from framehall.media.files import OpenMediaFile
from framehall.media.fmp4 import codec_strings
from framehall.media.segments import SegmentPlan

__all__ = ["PieceKind", "RunStart", "StreamLayout", "open_piece"]

# Keyframe times and plan starts come from the same FFprobe output; allow
# for its last printed digit.
_TIME_TOLERANCE = 2e-6
_OPEN_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NOCTTY | os.O_NONBLOCK
_POLL_SECONDS = 0.1
_RUN_FILE = "run.json"
_RUN_DIRECTORY = re.compile(r"run_(\d{4,})")
_MAX_RUN_FILE_BYTES = 4096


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
    """Paths of one stream in the transcode cache, and lookups across its runs."""

    def __init__(self, directory: Path, kind: PieceKind) -> None:
        if not directory.is_absolute():
            msg = f"stream directory must be absolute: {directory}"
            raise ValueError(msg)
        self.directory = directory
        self.kind = kind

    @property
    def init_path(self) -> Path:
        """The init segment served with every segment of the stream."""
        return self.directory / HLS_INIT_SEGMENT

    def run_directory(self, run: RunStart) -> Path:
        return self.directory / f"run_{run.number:04d}"

    def create_run(self, piece: int) -> RunStart:
        """Create the directory of a new run that makes ``piece`` servable.

        Worker side, before FFmpeg starts: the run gets the next free number
        and its ``run.json``, written atomically.
        """
        number = max((run.number for run in self.runs()), default=-1) + 1
        while True:
            run = RunStart.for_piece(number, piece, self.kind)
            try:
                self.run_directory(run).mkdir()
            except FileExistsError:  # a directory without run.json, or a race
                number += 1
                continue
            break
        record = {"number": run.number, "first": run.first, "valid_from": run.valid_from}
        directory = self.run_directory(run)
        temporary = directory / f".{_RUN_FILE}.tmp"
        temporary.write_text(json.dumps(record), encoding="utf-8")
        temporary.replace(directory / _RUN_FILE)
        return run

    def runs(self) -> list[RunStart]:
        """The runs of the stream, by number; directories without a valid record are left out."""
        found: list[RunStart] = []
        try:
            entries = list(os.scandir(self.directory))
        except FileNotFoundError:
            return found
        for entry in entries:
            match = _RUN_DIRECTORY.fullmatch(entry.name)
            if match is None or not entry.is_dir(follow_symlinks=False):
                continue
            run = _read_run(Path(entry.path) / _RUN_FILE)
            if run is not None and run.number == int(match.group(1)):
                found.append(run)
        return sorted(found, key=lambda run: run.number)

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
        if not 0 <= segment < plan.count:
            msg = f"segment {segment} is not in the plan"
            raise ValueError(msg)
        if self.kind is PieceKind.SEGMENT:
            return range(segment, segment + 1)
        first = _keyframe_at(keyframes, plan.starts[segment])
        if segment + 1 < plan.count:
            return range(first, _keyframe_at(keyframes, plan.starts[segment + 1]))
        return range(first, len(keyframes))

    def find_piece(self, runs: Sequence[RunStart], piece: int) -> Path | None:
        """A complete, servable file of ``piece`` from any run (the oldest run first)."""
        for run in sorted(runs, key=lambda item: item.number):
            if run.valid_from <= piece and _is_file(self.piece_path(run, piece)):
                return self.piece_path(run, piece)
        return None

    def publish_init(self, run: RunStart) -> bool:
        """Publish ``run``'s init segment as the stream's, unless one is published.

        FFmpeg writes the init segment before the first piece, so it is
        published only once a piece of the run exists, and only if it parses.
        The bytes are copied, so the published file never changes. Returns
        whether the stream has an init segment now.
        """
        if _is_file(self.init_path):
            return True
        source = self.run_directory(run) / HLS_INIT_SEGMENT
        if not any(_is_file(path) for path in self.run_directory(run).glob("*.m4s")):
            return False
        try:
            with open_piece(source) as file:
                data = os.pread(file.fd, file.size, 0)
            codec_strings(data)
        except MediaError:
            return False
        temporary = self.directory / f".{HLS_INIT_SEGMENT}.{secrets.token_hex(8)}"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            # Publish once: a link fails when another run published first.
            with contextlib.suppress(FileExistsError):
                os.link(temporary, self.init_path)
        finally:
            temporary.unlink(missing_ok=True)
        return True

    async def wait_for_pieces(
        self,
        runs: Callable[[], Sequence[RunStart]],
        pieces: range,
        *,
        max_wait: float,
        running: Callable[[], bool] = lambda: True,
    ) -> list[Path]:
        """Wait until every piece in ``pieces`` is complete and return their paths.

        ``runs`` returns the stream's runs (it may change while waiting; usually
        :meth:`runs`) and
        ``running`` whether a run that will write the missing pieces is still
        going. Raises :class:`SegmentNotReadyError` after ``max_wait`` seconds
        or once nothing is running and a piece is still missing.
        """
        deadline = time.monotonic() + max_wait
        while True:
            found = [self.find_piece(runs(), piece) for piece in pieces]
            if all(path is not None for path in found):
                return [path for path in found if path is not None]
            missing = pieces[[path is None for path in found].index(True)]
            if not running():
                # The run may have finished the piece right before it ended.
                found = [self.find_piece(runs(), piece) for piece in pieces]
                if all(path is not None for path in found):
                    return [path for path in found if path is not None]
                msg = f"piece {missing} of the stream was not written"
                raise SegmentNotReadyError(msg)
            if time.monotonic() >= deadline:
                msg = f"piece {missing} of the stream was not written in {max_wait:g} s"
                raise SegmentNotReadyError(msg)
            await asyncio.sleep(_POLL_SECONDS)


def open_piece(path: Path) -> OpenMediaFile:
    """Open a file of the transcode cache for reading (no link, regular file only)."""
    try:
        fd = os.open(path, _OPEN_FLAGS)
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


def _read_run(path: Path) -> RunStart | None:
    try:
        with open_piece(path) as file:
            if file.size > _MAX_RUN_FILE_BYTES:
                return None
            data = json.loads(os.pread(file.fd, file.size, 0))
        return RunStart(
            number=int(data["number"]),
            first=int(data["first"]),
            valid_from=int(data["valid_from"]),
        )
    except (MediaError, ValueError, KeyError, TypeError):
        return None


def _keyframe_at(keyframes: Sequence[float], seconds: float) -> int:
    """Ordinal of the keyframe at ``seconds`` (a plan start is always a keyframe)."""
    index = bisect.bisect_left(keyframes, seconds - _TIME_TOLERANCE)
    if index == len(keyframes) or abs(keyframes[index] - seconds) > _TIME_TOLERANCE:
        msg = f"no keyframe at {seconds:.6f} s: the plan was made from other keyframes"
        raise ValueError(msg)
    return index


def _is_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False
