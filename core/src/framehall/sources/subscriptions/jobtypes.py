"""Job types of subscriptions.

- ``sources.monitor`` (queue ``sources``, in the ``downloader``): read a
  subscription's listing (``list``) or the details of some of its items
  (``resolve``). One attempt; the cycle schedules the next.
- ``sources.subscriptions`` (queue ``default``, in the ``worker``, with
  Core's database role): the cycle. It reads finished monitor jobs, updates
  the items, creates downloads and starts the next monitor jobs. The worker
  claims a job only from the queue its type declares, so this type never
  runs in the downloader, even if a row of it appears on the ``sources``
  queue (security note SUB-4).

Monitor results are untrusted (security notes S9-2, SUB-3): the
downloader's role may change any column of a ``sources`` job. Core reads
only the job whose id it keeps in its own row, checks the size first,
parses strictly against these models, checks every id and URL with the
provider's own rules and cleans every text before it stores it.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from framehall.jobs.types import JobType
from framehall.sources.models import MAX_REMOTE_URL_LENGTH
from framehall.sources.subscriptions.model import SubscriptionKind
from framehall.sources.tasktypes import (
    EXTERNAL_ID_MAX,
    QUEUE,
    TITLE_MAX,
    ItemResult,
    ProviderId,
    SourceSearchTerms,
)

MONITOR_PRIORITY: Final = 20
"""After lookups (50), before downloads (0)."""
MONITOR_TIMEOUT: Final = timedelta(minutes=10)
CYCLE_QUEUE: Final = "default"
CYCLE_INTERVAL: Final = timedelta(minutes=1)
CYCLE_TIMEOUT: Final = timedelta(minutes=5)
CYCLE_KEY: Final = "source-subscriptions"

MAX_ENTRIES: Final = 5000
DEFAULT_MAX_ENTRIES: Final = 1000
RESOLVE_BATCH: Final = 20
ENTRY_TITLE_MAX: Final = 200
LIST_RESULT_MAX_BYTES: Final = 2 * 1024 * 1024
RESOLVE_RESULT_MAX_BYTES: Final = 512 * 1024
ERROR_CODE_PATTERN: Final = r"^[a-z][a-z0-9_]{0,63}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MonitorAction(StrEnum):
    LIST = "list"
    RESOLVE = "resolve"


ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=EXTERNAL_ID_MAX)]
RemoteUrl = Annotated[str, StringConstraints(min_length=1, max_length=MAX_REMOTE_URL_LENGTH)]


class ResolveRequest(_Strict):
    """An item to look up: by URL (playlists, channels) or by id (searches)."""

    external_id: ExternalId
    url: RemoteUrl | None = None


class MonitorPayload(_Strict):
    subscription_id: uuid.UUID
    action: MonitorAction
    provider_id: ProviderId
    kind: SubscriptionKind
    url: RemoteUrl | None = None
    search: SourceSearchTerms | None = None
    max_entries: int = Field(default=DEFAULT_MAX_ENTRIES, ge=1, le=MAX_ENTRIES)
    items: list[ResolveRequest] = Field(default_factory=list, max_length=RESOLVE_BATCH)


class EntryResult(_Strict):
    """One entry of a listing, in the listing's order."""

    external_id: ExternalId
    url: RemoteUrl
    title: str | None = Field(default=None, max_length=ENTRY_TITLE_MAX)
    published_at: AwareDatetime | None = None


class ListResult(_Strict):
    title: str = Field(default="", max_length=TITLE_MAX)
    entries: list[EntryResult] = Field(max_length=MAX_ENTRIES)
    truncated: bool = False


class ResolveFailure(_Strict):
    external_id: ExternalId
    code: Annotated[str, StringConstraints(pattern=ERROR_CODE_PATTERN)]


class ResolveResult(_Strict):
    items: list[ItemResult] = Field(default_factory=list, max_length=RESOLVE_BATCH)
    failures: list[ResolveFailure] = Field(default_factory=list, max_length=RESOLVE_BATCH)


class CyclePayload(_Strict):
    pass


MONITOR = JobType(
    "sources.monitor",
    MonitorPayload,
    queue=QUEUE,
    priority=MONITOR_PRIORITY,
    max_attempts=1,
    timeout=MONITOR_TIMEOUT,
)

CYCLE = JobType(
    "sources.subscriptions",
    CyclePayload,
    queue=CYCLE_QUEUE,
    max_attempts=5,
    timeout=CYCLE_TIMEOUT,
    retry_delay=timedelta(seconds=30),
    max_retry_delay=timedelta(minutes=10),
)
