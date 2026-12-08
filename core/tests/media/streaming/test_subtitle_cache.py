"""The subtitle cache below the transcode folder: converting, publishing, reading, sweeping."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest

from framehall.media import MediaPathError
from framehall.media.files import OpenMediaFile
from framehall.media.streaming.subtitles import (
    MAX_SUBTITLE_BYTES,
    TIMESTAMP_MAP,
    SubtitleState,
    discard_work,
    open_subtitle,
    publish_subtitles,
    remove_stale_subtitles,
    subtitle_key,
    subtitle_versions,
    subtitles_converted,
    with_timestamp_map,
    work_directory,
)

FFMPEG_VTT = b"WEBVTT\n\n00:00.021 --> 00:01.021\nHello from FRAMEHALL.\n"
VERSION = uuid.UUID("0193f1c2-0000-7000-8000-000000000001")
JOB = uuid.UUID("0193f1c2-0000-7000-8000-0000000000aa")
KEY = subtitle_key("1234:5678")


def _read(file: OpenMediaFile | SubtitleState) -> bytes:
    assert isinstance(file, OpenMediaFile)
    with file:
        return os.pread(file.fd, file.size, 0)


def _old(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then), follow_symlinks=False)


# with_timestamp_map


def test_the_timestamp_map_goes_into_the_header() -> None:
    assert with_timestamp_map(FFMPEG_VTT) == (
        b"WEBVTT\n"
        + TIMESTAMP_MAP.encode()
        + b"\n\n00:00.021 --> 00:01.021\nHello from FRAMEHALL.\n"
    )
    assert TIMESTAMP_MAP == "X-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:00:00:00.000"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"WEBVTT\n\n", b"WEBVTT\n" + TIMESTAMP_MAP.encode() + b"\n\n"),  # no cues
        (b"WEBVTT", b"WEBVTT\n" + TIMESTAMP_MAP.encode() + b"\n"),
        (b"\xef\xbb\xbfWEBVTT\r\n\r\n1\r\n", b"WEBVTT\n" + TIMESTAMP_MAP.encode() + b"\n\r\n1\r\n"),
        (
            b"WEBVTT - film\nX-TIMESTAMP-MAP=MPEGTS:0,LOCAL:00:00:00.000\nKind: captions\n\ncue",
            b"WEBVTT\n" + TIMESTAMP_MAP.encode() + b"\nKind: captions\n\ncue",
        ),
    ],
)
def test_timestamp_map_variants(data: bytes, expected: bytes) -> None:
    assert with_timestamp_map(data) == expected


@pytest.mark.parametrize(
    "data", [b"", b"WEBVTTX\n", b"1\n00:00:00,000 --> 00:00:01,000\n", b"WEBVTT\n\xff\xfe"]
)
def test_other_text_is_not_webvtt(data: bytes) -> None:
    assert with_timestamp_map(data) is None


# converting and publishing


def test_conversion_is_published_in_one_step(tmp_path: Path) -> None:
    assert open_subtitle(tmp_path, VERSION, KEY, 3) is SubtitleState.PENDING
    assert subtitle_versions(tmp_path) == []
    work = work_directory(tmp_path, VERSION, JOB)
    assert work == tmp_path / "subtitles" / str(VERSION) / f".work-{JOB}"
    (work / "3.vtt").write_bytes(FFMPEG_VTT)
    (work / "4.vtt").write_bytes(b"WEBVTT\n\n")
    (work / "5.vtt").write_bytes(b"not subtitles")
    (work / "6.vtt").write_bytes(b"WEBVTT\n\n" + b"x" * MAX_SUBTITLE_BYTES)
    (work / "stray.txt").write_bytes(b"left by FFmpeg")
    assert not subtitles_converted(tmp_path, VERSION, KEY)  # not visible while converting

    published = publish_subtitles(tmp_path, VERSION, KEY, JOB, [3, 4, 5, 6, 7])

    assert published == [3, 4]
    folder = tmp_path / "subtitles" / str(VERSION) / KEY
    assert sorted(path.name for path in folder.iterdir()) == ["3.vtt", "4.vtt"]
    assert not work.exists()
    assert subtitles_converted(tmp_path, VERSION, KEY)
    assert _read(open_subtitle(tmp_path, VERSION, KEY, 3)) == with_timestamp_map(FFMPEG_VTT)
    assert (folder / "3.vtt").stat().st_mode & 0o777 == 0o600
    for left_out in (5, 6, 7):  # not WebVTT, too large, not converted
        assert open_subtitle(tmp_path, VERSION, KEY, left_out) is SubtitleState.UNAVAILABLE
    assert subtitle_versions(tmp_path) == [VERSION]


def test_a_failed_conversion_publishes_an_empty_folder(tmp_path: Path) -> None:
    work = work_directory(tmp_path, VERSION, JOB)
    (work / "3.vtt").write_bytes(b"WEBVTT\n\n00:00.000 --> 00:01.000\nhalf")
    assert publish_subtitles(tmp_path, VERSION, KEY, JOB, []) == []
    assert subtitles_converted(tmp_path, VERSION, KEY)
    assert open_subtitle(tmp_path, VERSION, KEY, 3) is SubtitleState.UNAVAILABLE


def test_a_new_state_of_the_file_replaces_the_old_one(tmp_path: Path) -> None:
    old_key = subtitle_key("1:1")
    work = work_directory(tmp_path, VERSION, JOB)
    (work / "3.vtt").write_bytes(FFMPEG_VTT)
    publish_subtitles(tmp_path, VERSION, old_key, JOB, [3])
    second = uuid.uuid4()
    work = work_directory(tmp_path, VERSION, second)
    (work / "3.vtt").write_bytes(FFMPEG_VTT)
    publish_subtitles(tmp_path, VERSION, KEY, second, [3])
    assert not subtitles_converted(tmp_path, VERSION, old_key)
    assert subtitles_converted(tmp_path, VERSION, KEY)


def test_the_first_published_conversion_stays(tmp_path: Path) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    for job in (first, second):
        (work_directory(tmp_path, VERSION, job) / "3.vtt").write_bytes(FFMPEG_VTT)
    assert publish_subtitles(tmp_path, VERSION, KEY, first, [3]) == [3]
    publish_subtitles(tmp_path, VERSION, KEY, second, [3])
    version_folder = tmp_path / "subtitles" / str(VERSION)
    assert sorted(path.name for path in version_folder.iterdir()) == [KEY]
    assert _read(open_subtitle(tmp_path, VERSION, KEY, 3)) == with_timestamp_map(FFMPEG_VTT)


def test_a_retried_job_starts_with_an_empty_work_folder(tmp_path: Path) -> None:
    work = work_directory(tmp_path, VERSION, JOB)
    (work / "3.vtt").write_bytes(b"partial")
    work = work_directory(tmp_path, VERSION, JOB)
    assert list(work.iterdir()) == []
    discard_work(tmp_path, VERSION, JOB)
    assert not work.exists()
    discard_work(tmp_path, uuid.uuid4(), JOB)  # nothing there: no error


def test_links_in_the_cache_are_never_followed(tmp_path: Path) -> None:
    cache = tmp_path / "transcode"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "3.vtt").write_bytes(FFMPEG_VTT)
    (cache / "subtitles" / str(VERSION)).mkdir(parents=True)
    (cache / "subtitles" / str(VERSION) / KEY).symlink_to(outside)
    with pytest.raises(MediaPathError):
        open_subtitle(cache, VERSION, KEY, 3)

    other = uuid.uuid4()
    (cache / "subtitles" / str(other)).symlink_to(outside)
    with pytest.raises(OSError, match=r"Too many levels of symbolic links|Not a directory"):
        work_directory(cache, other, JOB)
    assert sorted(path.name for path in outside.iterdir()) == ["3.vtt"]

    linked_file = cache / "subtitles" / str(VERSION) / subtitle_key("2:2")
    linked_file.mkdir()
    (linked_file / "3.vtt").symlink_to(outside / "3.vtt")
    with pytest.raises(MediaPathError):
        open_subtitle(cache, VERSION, subtitle_key("2:2"), 3)


def test_keys_are_checked(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="key"):
        open_subtitle(tmp_path, VERSION, "../x", 3)
    with pytest.raises(ValueError, match="key"):
        publish_subtitles(tmp_path, VERSION, "ABC", JOB, [3])


# the sweep


def test_the_sweep_removes_subtitles_of_deleted_and_changed_files(tmp_path: Path) -> None:
    deleted, young, kept = uuid.uuid4(), uuid.uuid4(), VERSION
    for version in (deleted, young, kept):
        (work_directory(tmp_path, version, JOB) / "3.vtt").write_bytes(FFMPEG_VTT)
        publish_subtitles(tmp_path, version, KEY, JOB, [3])
    subtitles = tmp_path / "subtitles"
    _old(subtitles / str(deleted), 600)
    stale = subtitles / str(kept) / subtitle_key("0:0")
    stale.mkdir()
    abandoned = work_directory(tmp_path, kept, uuid.uuid4())
    _old(abandoned, 3 * 3600)
    running = work_directory(tmp_path, kept, uuid.uuid4())
    (subtitles / "notes").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.vtt").write_bytes(b"WEBVTT\n")
    linked = uuid.uuid4()
    (subtitles / str(linked)).symlink_to(outside)

    removed = remove_stale_subtitles(
        tmp_path, {kept: KEY, linked: KEY}, grace=120, work_grace=2 * 3600
    )

    assert removed == 4  # the deleted file, the stale key, the abandoned work, the link
    assert not (subtitles / str(deleted)).exists()
    assert (subtitles / str(young)).exists()  # not old enough to tell
    assert not stale.exists()
    assert not abandoned.exists()
    assert running.exists()
    assert subtitles_converted(tmp_path, kept, KEY)
    assert (subtitles / "notes").exists()
    assert not (subtitles / str(linked)).is_symlink()
    assert (outside / "keep.vtt").exists()


def test_sweeping_without_subtitles(tmp_path: Path) -> None:
    assert remove_stale_subtitles(tmp_path, {}, grace=0, work_grace=0) == 0
    assert subtitle_versions(tmp_path / "missing") == []
