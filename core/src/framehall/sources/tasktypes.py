"""Job types of Source Manager tasks: lookups and index refreshes.

Core asks no provider: everything that reaches a provider's network or its
state files runs as a job on the ``sources`` queue in the ``downloader``
container, and the API reads the job's result (``tasks``).

- ``sources.lookup``: resolve a URL, search a provider or run a provider's
  self-test. One attempt; the user asks again. Lookups go before downloads
  in the queue (higher priority), so a running download does not hold up a
  search for long.
- ``sources.refresh``: refresh a provider's index (the MediathekView film
  list). One per provider at a time.

The result models are what the downloader writes and what Core reads back.
Core treats every result as untrusted input (security note S9-2): the
downloader's database role may change any column of a ``sources`` job, so
Core checks the size before parsing, parses strictly against these models
and checks every item again as a ``RemoteItem``. Thumbnails and links are
not carried: clients must not load remote images (S9-2), and the API shows
no remote links yet.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from framehall.jobs.types import JobType
from framehall.sources.models import (
    MAX_REMOTE_URL_LENGTH,
    MAX_SEARCH_TEXT_LENGTH,
    Availability,
    ItemKind,
    LicenseInfo,
    RemoteItem,
    SearchOrder,
    SearchQuery,
)

QUEUE: Final = "sources"
LOOKUP_PRIORITY: Final = 50
REFRESH_PRIORITY: Final = 10
LOOKUP_TIMEOUT: Final = timedelta(minutes=2)
REFRESH_TIMEOUT: Final = timedelta(hours=1)

PROVIDER_ID_PATTERN: Final = r"^[a-z][a-z0-9-]{1,39}$"
EXTERNAL_ID_MAX: Final = 2048
TITLE_MAX: Final = 500
DESCRIPTION_MAX: Final = 5000
NAME_MAX: Final = 200
CURSOR_MAX: Final = 1024
MAX_ITEMS: Final = 100
MAX_CHECKS: Final = 20
CHECK_DETAIL_MAX: Final = 200
MAX_DURATION_SECONDS: Final = 10_000_000
MAX_SIZE_BYTES: Final = 2**53


class SourceTaskKind(StrEnum):
    URL = "url"
    SEARCH = "search"
    TEST = "test"
    REFRESH = "refresh"


LOOKUP_KINDS: Final = frozenset({SourceTaskKind.URL, SourceTaskKind.SEARCH, SourceTaskKind.TEST})
ITEM_KINDS: Final = frozenset({SourceTaskKind.URL, SourceTaskKind.SEARCH})
"""Lookups whose results can be downloaded."""

ProviderId = Annotated[str, StringConstraints(pattern=PROVIDER_ID_PATTERN)]


def _clip(value: str | None, limit: int) -> str | None:
    return None if value is None else value[:limit]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# Payloads


class SourceSearchTerms(_Strict):
    """A ``SearchQuery`` as JSON."""

    text: str = Field(default="", max_length=MAX_SEARCH_TEXT_LENGTH)
    channel: str | None = Field(default=None, max_length=MAX_SEARCH_TEXT_LENGTH)
    series: str | None = Field(default=None, max_length=MAX_SEARCH_TEXT_LENGTH)
    min_duration_seconds: int | None = Field(default=None, ge=0, le=MAX_DURATION_SECONDS)
    max_duration_seconds: int | None = Field(default=None, ge=0, le=MAX_DURATION_SECONDS)
    include_future: bool = False
    order: SearchOrder = SearchOrder.NEWEST

    def to_query(self) -> SearchQuery:
        return SearchQuery(
            text=self.text,
            channel=self.channel,
            series=self.series,
            min_duration_seconds=self.min_duration_seconds,
            max_duration_seconds=self.max_duration_seconds,
            include_future=self.include_future,
            order=self.order,
        )


class LookupPayload(_Strict):
    task_id: uuid.UUID
    kind: SourceTaskKind
    provider_id: ProviderId
    url: str | None = Field(default=None, max_length=MAX_REMOTE_URL_LENGTH)
    search: SourceSearchTerms | None = None
    cursor: str | None = Field(default=None, max_length=CURSOR_MAX)


class RefreshPayload(_Strict):
    task_id: uuid.UUID
    provider_id: ProviderId


# Results


class LicenseResult(_Strict):
    name: str = Field(max_length=NAME_MAX)
    spdx_id: str | None = Field(default=None, max_length=64)
    attribution: str | None = Field(default=None, max_length=NAME_MAX)


class ItemResult(_Strict):
    """A ``RemoteItem`` as JSON, without thumbnails and licence links."""

    external_id: str = Field(min_length=1, max_length=EXTERNAL_ID_MAX)
    kind: ItemKind
    title: str = Field(max_length=TITLE_MAX)
    url: str = Field(min_length=1, max_length=MAX_REMOTE_URL_LENGTH)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    duration_seconds: float | None = Field(default=None, ge=0, le=MAX_DURATION_SECONDS)
    size_bytes: int | None = Field(default=None, ge=0, le=MAX_SIZE_BYTES)
    published_at: AwareDatetime | None = None
    available_from: AwareDatetime | None = None
    available_until: AwareDatetime | None = None
    availability: Availability = Availability.AVAILABLE
    drm_protected: bool = False
    license: LicenseResult | None = None
    channel: str | None = Field(default=None, max_length=NAME_MAX)
    series: str | None = Field(default=None, max_length=NAME_MAX)
    private_copy_eligible: bool = False

    @classmethod
    def of(cls, item: RemoteItem) -> Self:
        """The item as the downloader stores it; long texts are cut."""
        license_result = None
        if item.license is not None:
            license_result = LicenseResult(
                name=item.license.name[:NAME_MAX],
                spdx_id=_clip(item.license.spdx_id, 64),
                attribution=_clip(item.license.attribution, NAME_MAX),
            )
        return cls(
            external_id=item.external_id,
            kind=item.kind,
            title=item.title[:TITLE_MAX],
            url=item.url,
            description=_clip(item.description, DESCRIPTION_MAX),
            duration_seconds=item.duration_seconds,
            size_bytes=item.size_bytes,
            published_at=item.published_at,
            available_from=item.available_from,
            available_until=item.available_until,
            availability=item.availability,
            drm_protected=item.drm_protected,
            license=license_result,
            channel=_clip(item.channel, NAME_MAX),
            series=_clip(item.series, NAME_MAX),
            private_copy_eligible=item.private_copy_eligible,
        )


class LookupResult(_Strict):
    """Items of a URL lookup (one) or a search page."""

    items: list[ItemResult] = Field(max_length=MAX_ITEMS)
    next_cursor: str | None = Field(default=None, max_length=CURSOR_MAX)
    total: int | None = Field(default=None, ge=0)


class SourceSelfTestCheck(_Strict):
    name: str = Field(min_length=1, max_length=64)
    passed: bool
    detail: str = Field(default="", max_length=CHECK_DETAIL_MAX)


class SourceSelfTestResult(_Strict):
    passed: bool
    checks: list[SourceSelfTestCheck] = Field(max_length=MAX_CHECKS)


class SourceRefreshResult(_Strict):
    updated: bool
    entries: int | None = Field(default=None, ge=0)
    skipped_entries: int = Field(default=0, ge=0)


def license_of(result: LicenseResult | None) -> LicenseInfo | None:
    if result is None:
        return None
    return LicenseInfo(name=result.name, spdx_id=result.spdx_id, attribution=result.attribution)


LOOKUP = JobType(
    "sources.lookup",
    LookupPayload,
    queue=QUEUE,
    priority=LOOKUP_PRIORITY,
    max_attempts=1,
    timeout=LOOKUP_TIMEOUT,
)

REFRESH = JobType(
    "sources.refresh",
    RefreshPayload,
    queue=QUEUE,
    priority=REFRESH_PRIORITY,
    max_attempts=1,
    timeout=REFRESH_TIMEOUT,
)


def refresh_key(provider_id: str) -> str:
    return f"source-refresh:{provider_id}"
