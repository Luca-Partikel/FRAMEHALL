"""Free space checks for download destinations.

A destination keeps a reserve: the larger of ``min_free_bytes`` and
``min_free_percent`` of the volume, so downloads never fill the disk that
the library, the database or the transcoder also need. The scheduler
(``scheduler.plan``) gets the bytes above the reserve per destination and
holds back downloads that would not fit.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

GIB: Final = 1024**3


@dataclass(frozen=True, slots=True)
class StorageStatus:
    total_bytes: int
    free_bytes: int
    """Bytes an unprivileged process may still write (``f_bavail``)."""


def read_storage(
    directory: Path, *, statvfs: Callable[[Path], os.statvfs_result] = os.statvfs
) -> StorageStatus:
    """Size and free space of the volume that holds ``directory``."""
    info = statvfs(directory)
    return StorageStatus(
        total_bytes=info.f_blocks * info.f_frsize, free_bytes=info.f_bavail * info.f_frsize
    )


@dataclass(frozen=True, slots=True)
class StoragePolicy:
    min_free_bytes: int = 2 * GIB
    min_free_percent: int = 2

    def __post_init__(self) -> None:
        if self.min_free_bytes < 0 or not 0 <= self.min_free_percent <= 50:
            msg = "min_free_bytes must not be negative; min_free_percent must be 0 to 50"
            raise ValueError(msg)

    def reserve(self, status: StorageStatus) -> int:
        return max(self.min_free_bytes, status.total_bytes * self.min_free_percent // 100)

    def available(self, status: StorageStatus) -> int:
        """Bytes that downloads may still write; never negative."""
        return max(status.free_bytes - self.reserve(status), 0)


@dataclass(frozen=True, slots=True)
class StorageCheck:
    ok: bool
    available_bytes: int
    reason: str | None
    """``insufficient_space`` when not ``ok``."""


def check_space(
    status: StorageStatus,
    policy: StoragePolicy,
    *,
    needed_bytes: int | None,
    reserved_bytes: int = 0,
) -> StorageCheck:
    """Whether ``needed_bytes`` fit above the reserve, after ``reserved_bytes``
    that running downloads will still write. Unknown sizes need some room,
    and so does every other size: an announced size can be too small, so
    nothing is written once no room is left above the reserve."""
    if (needed_bytes is not None and needed_bytes < 0) or reserved_bytes < 0:
        msg = "sizes must not be negative"
        raise ValueError(msg)
    available = max(policy.available(status) - reserved_bytes, 0)
    fits = available > 0 and (needed_bytes is None or needed_bytes <= available)
    return StorageCheck(
        ok=fits, available_bytes=available, reason=None if fits else "insufficient_space"
    )
