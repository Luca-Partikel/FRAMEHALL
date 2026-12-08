"""Which downloads start next.

``plan`` looks at all downloads and returns the ones to start now, without
changing anything: the job framework (WP-B5) starts them in one
transaction. The rules:

- **Order:** higher priority first, then the oldest; a paused, interrupted
  or retried download keeps its place.
- **Limits:** at most ``max_running`` at a time, and at most
  ``max_running_per_provider`` per provider (overrides per provider id), so
  one platform cannot take every slot and no platform gets many parallel
  connections from one server.
- **Storage:** a download starts only if its destination keeps the
  reserve after every running download there has finished. A download that
  does not fit waits; smaller ones behind it may start. A download of
  unknown size needs some room above the reserve.
- **One per target:** a download whose item and destination are already
  being downloaded waits, because both would share partial files (for
  YouTube the staging directory).
- **Time limits:** running downloads past their deadline are listed as
  ``overdue`` for the worker to stop (review note N7).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Final

from framehall.sources.downloads.model import Download, DownloadState

MAX_PARALLEL: Final = 32


def _check_slots(name: str, value: int) -> None:
    if not 1 <= value <= MAX_PARALLEL:
        msg = f"{name} must be between 1 and {MAX_PARALLEL}"
        raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class QueueLimits:
    """Administrator limits for the download queue."""

    max_running: int = 3
    max_running_per_provider: int = 2
    provider_overrides: Mapping[str, int] = field(default_factory=dict)
    time_limit: timedelta = timedelta(hours=6)
    """Longest time one attempt may run (review note N7)."""

    def __post_init__(self) -> None:
        _check_slots("max_running", self.max_running)
        _check_slots("max_running_per_provider", self.max_running_per_provider)
        for provider_id, value in self.provider_overrides.items():
            _check_slots(f"provider_overrides[{provider_id!r}]", value)
        if not timedelta(minutes=1) <= self.time_limit <= timedelta(days=7):
            msg = "time_limit must be between one minute and seven days"
            raise ValueError(msg)
        object.__setattr__(
            self, "provider_overrides", MappingProxyType(dict(self.provider_overrides))
        )

    def for_provider(self, provider_id: str) -> int:
        return self.provider_overrides.get(provider_id, self.max_running_per_provider)


def queue_order(download: Download) -> tuple[int, datetime, str]:
    """Sort key: higher priority first, then the oldest, then the id."""
    return (-int(download.priority), download.created_at, download.id)


@dataclass(frozen=True, slots=True)
class SchedulePlan:
    start: tuple[Download, ...]
    """Downloads to start now, in this order."""
    waiting_for_storage: tuple[Download, ...]
    """Due downloads whose destination has too little free space."""
    overdue: tuple[Download, ...]
    """Running downloads past their time limit, to be stopped and expired."""


def plan(
    downloads: Iterable[Download],
    limits: QueueLimits,
    *,
    now: datetime,
    available_bytes: Mapping[str, int] | None = None,
) -> SchedulePlan:
    """Decide which due downloads to start.

    ``available_bytes`` maps a destination id to the bytes that may still be
    written there (free space minus the reserve, see ``storage.py``).
    Destinations without an entry are not checked.
    """
    items = list(downloads)
    running = [item for item in items if item.state is DownloadState.RUNNING]
    overdue = tuple(item for item in running if item.is_overdue(now))
    # Overdue downloads hold their slots until the worker has stopped them.
    per_provider = Counter(item.provider_id for item in running)
    free_slots = limits.max_running - len(running)
    budget = _storage_budget(running, available_bytes or {})
    busy = {item.target for item in running}

    start: list[Download] = []
    waiting: list[Download] = []
    for candidate in sorted((item for item in items if item.is_due(now)), key=queue_order):
        if free_slots <= 0:
            break
        if candidate.target in busy:
            continue
        if per_provider[candidate.provider_id] >= limits.for_provider(candidate.provider_id):
            continue
        if not _fits(candidate, budget):
            waiting.append(candidate)
            continue
        start.append(candidate)
        busy.add(candidate.target)
        free_slots -= 1
        per_provider[candidate.provider_id] += 1
        if candidate.destination_id in budget:
            budget[candidate.destination_id] -= candidate.remaining_bytes or 0
    return SchedulePlan(start=tuple(start), waiting_for_storage=tuple(waiting), overdue=overdue)


def _storage_budget(running: Iterable[Download], available: Mapping[str, int]) -> dict[str, int]:
    budget = dict(available)
    for item in running:
        if item.destination_id in budget:
            budget[item.destination_id] -= item.remaining_bytes or 0
    return budget


def _fits(candidate: Download, budget: Mapping[str, int]) -> bool:
    if candidate.destination_id not in budget:
        return True
    room = budget[candidate.destination_id]
    needed = candidate.remaining_bytes
    # Some room in every case: a retry that already wrote more than the
    # announced size has 0 bytes "left", but its file is still growing.
    return room > 0 and (needed is None or needed <= room)
