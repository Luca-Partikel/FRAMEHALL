"""Work directories and placing finished files (security review notes S5-1, S5-2)."""

from __future__ import annotations

import os
import re
import stat
import uuid
from pathlib import Path, PurePosixPath

import pytest

from framehall.sources.downloads.workdir import (
    STAGING_FOLDER,
    check_work_directory,
    finished_file,
    hold_work_directory,
    open_root,
    place,
    remove_work_directory,
    work_directory,
)
from framehall.sources.errors import DestinationError

DOWNLOAD_ID = str(uuid.UUID("01938a6e-0000-7000-8000-000000000001"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "Downloads"
    path.mkdir()
    path.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)  # as the installer creates it
    return path


def test_work_directory_is_a_hidden_folder_inside_the_root(root: Path) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    assert workdir == root / STAGING_FOLDER / DOWNLOAD_ID
    assert workdir.is_dir()
    assert oct(workdir.stat().st_mode & 0o777) == oct(0o700)
    # A second attempt reuses it with its partial files.
    (workdir / "film.mp4.part").write_bytes(b"half")
    assert work_directory(root, DOWNLOAD_ID) == workdir
    assert (workdir / "film.mp4.part").read_bytes() == b"half"


def test_work_directory_refuses_a_planted_link(root: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / STAGING_FOLDER).symlink_to(elsewhere)
    with pytest.raises(DestinationError) as caught:
        work_directory(root, DOWNLOAD_ID)
    assert caught.value.reason == "unsafe_path"
    assert list(elsewhere.iterdir()) == []


def test_work_directory_refuses_a_linked_download_folder(root: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / STAGING_FOLDER).mkdir()
    (root / STAGING_FOLDER / DOWNLOAD_ID).symlink_to(elsewhere)
    with pytest.raises(DestinationError, match="unsafe_path"):
        work_directory(root, DOWNLOAD_ID)


def test_root_must_be_a_real_folder(root: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(root)
    with pytest.raises(DestinationError, match="unsafe_path"), open_root(link):
        pass
    with pytest.raises(DestinationError, match="unavailable"), open_root(tmp_path / "missing"):
        pass
    with pytest.raises(ValueError, match="UUID"):
        work_directory(root, "../escape")


def test_finished_file_ignores_partial_and_staging_files(root: Path) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    assert finished_file(workdir) is None
    (workdir / "download.mp4.part").write_bytes(b"x")
    (workdir / "download.mp4.part.validator").write_text("etag")
    (workdir / "framehall-abc").mkdir()
    (workdir / "framehall-abc" / "download.f137.mp4").write_bytes(b"x")
    (workdir / ".hidden").write_bytes(b"x")
    assert finished_file(workdir) is None
    (workdir / "download.mp4").write_bytes(b"video")
    assert finished_file(workdir) == workdir / "download.mp4"


def test_finished_file_refuses_links_and_ambiguity(root: Path, tmp_path: Path) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    target = tmp_path / "secret.mkv"
    target.write_bytes(b"secret")
    (workdir / "download.mkv").symlink_to(target)
    with pytest.raises(DestinationError, match="unsafe_path"):
        finished_file(workdir)
    (workdir / "download.mkv").unlink()
    (workdir / "a.mp4").write_bytes(b"a")
    (workdir / "b.mp4").write_bytes(b"b")
    with pytest.raises(DestinationError, match="unsafe_path"):
        finished_file(workdir)


def test_place_creates_folders_and_never_replaces(root: Path) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    stem = PurePosixPath("YouTube/Some Channel/Talk [abc]")
    first = workdir / "download.MP4"
    first.write_bytes(b"one")
    placed = place(root, DOWNLOAD_ID, first, stem, ".mp4")
    assert placed == PurePosixPath("YouTube/Some Channel/Talk [abc].mp4")
    assert not first.exists()
    second = workdir / "download.mp4"
    second.write_bytes(b"two")
    placed = place(root, DOWNLOAD_ID, second, stem, ".mp4")
    assert placed == PurePosixPath("YouTube/Some Channel/Talk [abc] (2).mp4")
    folder = root / "YouTube" / "Some Channel"
    assert (folder / "Talk [abc].mp4").read_bytes() == b"one"
    assert (folder / "Talk [abc] (2).mp4").read_bytes() == b"two"
    assert oct(folder.stat().st_mode & 0o777) == oct(0o750)
    assert oct((folder / "Talk [abc].mp4").stat().st_mode & 0o777) == oct(0o640)


@pytest.mark.parametrize("extension", ["mp4", ".tar;rm", "./mp4", "/.mp4"])
def test_place_refuses_odd_extensions(root: Path, extension: str) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    source = workdir / "download.mp4"
    source.write_bytes(b"x")
    with pytest.raises(DestinationError, match="unsafe_path"):
        place(root, DOWNLOAD_ID, source, PurePosixPath("Film"), extension)


def test_place_takes_only_files_of_its_own_work_directory(root: Path, tmp_path: Path) -> None:
    work_directory(root, DOWNLOAD_ID)
    stray = tmp_path / "stray.mp4"
    stray.write_bytes(b"x")
    with pytest.raises(DestinationError, match="unsafe_path"):
        place(root, DOWNLOAD_ID, stray, PurePosixPath("Film"), ".mp4")


def test_place_refuses_a_hard_linked_file(root: Path, tmp_path: Path) -> None:
    """DJ-1: a hard link to someone else's file must not be published."""
    workdir = work_directory(root, DOWNLOAD_ID)
    other = root / "someone-else.mp4"
    other.write_bytes(b"private")
    os.link(other, workdir / "download.mp4")
    with pytest.raises(DestinationError, match="unsafe_path"):
        place(root, DOWNLOAD_ID, workdir / "download.mp4", PurePosixPath("Film"), ".mp4")
    assert not (root / "Film.mp4").exists()
    assert other.read_bytes() == b"private"


def test_place_refuses_a_link_planted_as_a_template_folder(root: Path, tmp_path: Path) -> None:
    """S5-1: someone with access to the share replaces a folder with a link."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "YouTube").symlink_to(outside)
    workdir = work_directory(root, DOWNLOAD_ID)
    source = workdir / "download.mp4"
    source.write_bytes(b"x")
    with pytest.raises(DestinationError, match="unsafe_path"):
        place(root, DOWNLOAD_ID, source, PurePosixPath("YouTube/Film"), ".mp4")
    assert list(outside.iterdir()) == []
    assert source.exists()


def test_place_refuses_a_planted_link_at_the_file_name(root: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("keep")
    (root / "Film.mp4").symlink_to(secret)
    workdir = work_directory(root, DOWNLOAD_ID)
    source = workdir / "download.mp4"
    source.write_bytes(b"film")
    # The link counts as an existing file: never followed, never replaced.
    placed = place(root, DOWNLOAD_ID, source, PurePosixPath("Film"), ".mp4")
    assert placed == PurePosixPath("Film (2).mp4")
    assert secret.read_text() == "keep"


@pytest.mark.parametrize(
    "stem", ["", "/abs/Film", ".hidden/Film", "Shows/.Film", "../Film", "Show/poster", "Fanart"]
)
def test_place_refuses_unsafe_stems(root: Path, stem: str) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    source = workdir / "download.mp4"
    source.write_bytes(b"x")
    with pytest.raises(DestinationError, match="unsafe_path"):
        place(root, DOWNLOAD_ID, source, PurePosixPath(stem), ".mp4")


def test_remove_work_directory(root: Path, tmp_path: Path) -> None:
    remove_work_directory(root, DOWNLOAD_ID)  # nothing there yet
    workdir = work_directory(root, DOWNLOAD_ID)
    (workdir / "framehall-x").mkdir()
    (workdir / "framehall-x" / "part.mp4").write_bytes(b"x")
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "file").write_text("keep")
    (workdir / "link").symlink_to(outside)
    remove_work_directory(root, DOWNLOAD_ID)
    assert not workdir.exists()
    assert (outside / "file").read_text() == "keep"
    assert (root / STAGING_FOLDER).is_dir()


def test_remove_work_directory_refuses_a_planted_link(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "file").write_text("keep")
    (root / STAGING_FOLDER).mkdir()
    os.symlink(outside, root / STAGING_FOLDER / DOWNLOAD_ID)
    with pytest.raises(DestinationError, match="unsafe_path"):
        remove_work_directory(root, DOWNLOAD_ID)
    assert (outside / "file").read_text() == "keep"


def test_work_directory_must_be_private(root: Path) -> None:
    """DJ-1: a work directory others can enter is not reused, and not deleted."""
    workdir = work_directory(root, DOWNLOAD_ID)
    (workdir / "download.mp4.part").write_bytes(b"x")
    workdir.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)  # 0750: others in the group can enter
    with pytest.raises(DestinationError, match="unsafe_path"):
        work_directory(root, DOWNLOAD_ID)
    with pytest.raises(DestinationError, match="unsafe_path"):
        remove_work_directory(root, DOWNLOAD_ID)
    assert (workdir / "download.mp4.part").exists()


def test_resumed_partials_must_be_ours(root: Path, tmp_path: Path) -> None:
    workdir = work_directory(root, DOWNLOAD_ID)
    (workdir / "framehall-abc").mkdir()
    (workdir / "framehall-abc" / "download.f137.mp4.part").write_bytes(b"x")
    (workdir / "download.mp4.part").write_bytes(b"x")
    check_work_directory(root, DOWNLOAD_ID)

    foreign = tmp_path / "foreign.mp4"
    foreign.write_bytes(b"theirs")
    (workdir / "framehall-abc" / "linked.part").hardlink_to(foreign)
    with pytest.raises(DestinationError, match="unsafe_path"):
        check_work_directory(root, DOWNLOAD_ID)
    (workdir / "framehall-abc" / "linked.part").unlink()

    (workdir / "framehall-abc" / "pointer.part").symlink_to(foreign)
    with pytest.raises(DestinationError, match="unsafe_path"):
        check_work_directory(root, DOWNLOAD_ID)
    (workdir / "framehall-abc" / "pointer.part").unlink()

    if os.geteuid() == 0:  # only root can give a file away
        os.chown(workdir / "download.mp4.part", 4242, 4242)
        with pytest.raises(DestinationError, match="unsafe_path"):
            check_work_directory(root, DOWNLOAD_ID)


def test_a_root_that_is_not_the_recorded_folder_is_not_touched(root: Path) -> None:
    """IR-10: nothing is created, placed or removed in a different folder."""
    info = root.stat()
    recorded = (info.st_dev, info.st_ino)
    other = (info.st_dev, info.st_ino + 1)
    with pytest.raises(DestinationError, match="import_root_changed"):
        work_directory(root, DOWNLOAD_ID, other)
    assert list(root.iterdir()) == []
    workdir = work_directory(root, DOWNLOAD_ID, recorded)
    finished = workdir / "download.mp4"
    finished.write_bytes(b"film")
    stem = PurePosixPath("Film")
    with pytest.raises(DestinationError, match="import_root_changed"):
        place(root, DOWNLOAD_ID, finished, stem, ".mp4", other)
    with pytest.raises(DestinationError, match="import_root_changed"):
        check_work_directory(root, DOWNLOAD_ID, other)
    with pytest.raises(DestinationError, match="import_root_changed"):
        remove_work_directory(root, DOWNLOAD_ID, other)
    assert finished.exists()
    assert place(root, DOWNLOAD_ID, finished, stem, ".mp4", recorded) == PurePosixPath("Film.mp4")


def test_a_root_others_may_write_to_needs_the_sticky_bit(root: Path) -> None:
    """DJ-7: whoever can rename entries in the root could swap the staging folder."""
    owner_only = stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP
    root.chmod(owner_only | stat.S_IWGRP)
    with pytest.raises(DestinationError, match="writable_by_others"):
        work_directory(root, DOWNLOAD_ID)
    assert list(root.iterdir()) == []
    root.chmod(owner_only | stat.S_IWGRP | stat.S_ISVTX)
    assert work_directory(root, DOWNLOAD_ID).is_dir()
    root.chmod(owner_only)
    assert work_directory(root, DOWNLOAD_ID).is_dir()


def test_a_root_owned_by_someone_else_is_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DJ-7b: a sticky folder's owner may still rename any entry in it."""
    sticky_for_all = stat.S_IRWXU | stat.S_IRWXG | stat.S_IRWXO | stat.S_ISVTX
    root.chmod(sticky_for_all)
    if os.geteuid() == 0:
        os.chown(root, 1000, 1000)
    else:  # files can only be given away as root: be someone else instead
        uid = os.geteuid() + 1
        monkeypatch.setattr(os, "geteuid", lambda: uid)
    with pytest.raises(DestinationError, match="root_not_owned"):
        work_directory(root, DOWNLOAD_ID)
    assert list(root.iterdir()) == []


def test_a_held_work_directory_is_named_by_its_descriptor(root: Path, tmp_path: Path) -> None:
    """DJ-7c: the path handed to providers follows the folder, not its name."""
    with hold_work_directory(root, DOWNLOAD_ID) as held:
        assert re.fullmatch(rf"/proc/{os.getpid()}/fd/\d+", str(held))
        root.rename(tmp_path / "moved")
        (held / "film.mp4.part").write_bytes(b"partial")
        assert finished_file(held) is None
        (held / "film.mp4.part").rename(held / "film.mp4")
        assert finished_file(held) == held / "film.mp4"
    work = tmp_path / "moved" / STAGING_FOLDER / DOWNLOAD_ID
    assert os.listdir(work) == ["film.mp4"]


def test_holding_checks_what_an_earlier_attempt_left(root: Path, tmp_path: Path) -> None:
    work = work_directory(root, DOWNLOAD_ID)
    (work / "film.mp4.part").symlink_to(tmp_path / "someone-elses-file")
    with (
        pytest.raises(DestinationError, match="unsafe_path"),
        hold_work_directory(root, DOWNLOAD_ID),
    ):
        pass


def test_placing_needs_the_folder_the_root_still_has(root: Path, tmp_path: Path) -> None:
    """A finished file in a held folder whose root was replaced is not placed."""
    with hold_work_directory(root, DOWNLOAD_ID) as held:
        (held / "film.mp4").write_bytes(b"film")
        root.rename(tmp_path / "moved")
        root.mkdir(mode=stat.S_IRWXU)
        work_directory(root, DOWNLOAD_ID)  # a fresh one of ours at the same name
        with pytest.raises(DestinationError, match="unsafe_path"):
            place(root, DOWNLOAD_ID, held / "film.mp4", PurePosixPath("Film"), ".mp4")
    assert sorted(os.listdir(root)) == [STAGING_FOLDER]
