"""Free space checks for download destinations (WP-S5)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from framehall.sources.downloads import (
    StorageCheck,
    StoragePolicy,
    StorageStatus,
    check_space,
    read_storage,
)
from framehall.sources.downloads.storage import GIB


def test_read_storage_uses_the_space_an_unprivileged_process_may_use(tmp_path: Path) -> None:
    def statvfs(_path: Path) -> os.statvfs_result:
        info = SimpleNamespace(f_blocks=1000, f_bavail=200, f_bfree=300, f_frsize=4096)
        return info  # type: ignore[return-value]

    assert read_storage(tmp_path, statvfs=statvfs) == StorageStatus(4096_000, 819_200)
    real = read_storage(tmp_path)
    assert 0 <= real.free_bytes <= real.total_bytes


def test_the_reserve_is_the_larger_of_bytes_and_percent() -> None:
    policy = StoragePolicy(min_free_bytes=2 * GIB, min_free_percent=2)
    assert policy.reserve(StorageStatus(total_bytes=10 * GIB, free_bytes=5 * GIB)) == 2 * GIB
    big = StorageStatus(total_bytes=1000 * GIB, free_bytes=50 * GIB)
    assert policy.reserve(big) == 20 * GIB
    assert policy.available(big) == 30 * GIB
    assert policy.available(StorageStatus(total_bytes=10 * GIB, free_bytes=GIB)) == 0


def test_check_space() -> None:
    policy = StoragePolicy(min_free_bytes=100, min_free_percent=0)
    status = StorageStatus(total_bytes=10_000, free_bytes=1_100)
    assert check_space(status, policy, needed_bytes=1_000) == StorageCheck(True, 1_000, None)
    assert check_space(status, policy, needed_bytes=1_001) == StorageCheck(
        False, 1_000, "insufficient_space"
    )
    assert not check_space(status, policy, needed_bytes=600, reserved_bytes=500).ok
    assert check_space(status, policy, needed_bytes=None).ok
    assert not check_space(status, policy, needed_bytes=None, reserved_bytes=5_000).ok
    # Nothing is written once the reserve is reached, not even "0 bytes more"
    # of a file that has grown past its announced size.
    assert check_space(status, policy, needed_bytes=0).ok
    at_reserve = StorageStatus(total_bytes=10_000, free_bytes=100)
    assert check_space(at_reserve, policy, needed_bytes=0) == StorageCheck(
        False, 0, "insufficient_space"
    )


def test_invalid_values_are_refused() -> None:
    with pytest.raises(ValueError, match="min_free"):
        StoragePolicy(min_free_bytes=-1)
    with pytest.raises(ValueError, match="min_free"):
        StoragePolicy(min_free_percent=60)
    status = StorageStatus(total_bytes=1, free_bytes=1)
    with pytest.raises(ValueError, match="negative"):
        check_space(status, StoragePolicy(), needed_bytes=-1)
