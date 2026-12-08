"""Database tables of the Source Manager: provider settings and downloads.

- ``source_providers``: the provider registry's persisted state (enabled,
  settings). Settings are plain JSON: until secrets are encrypted at rest
  (security review finding 3), no provider with secret settings may store
  them (``store.PostgresProviderStateStore`` refuses).
- ``source_downloads``: downloads as users see them. The state machine is
  ``downloads.model.Download``; one ``sources.download`` job runs one attempt.
- ``source_import_roots``: the folder Core sees at each import root, which
  the downloader compares with its own mount before writing (security note
  IR-10).
- ``source_tasks``: lookups and index refreshes users started; Core's own
  record of who started a task and when (security note S9-1).
- ``source_subscriptions`` and ``source_subscription_items``: watched
  sources and every item they listed (WP-S6). Core only, like
  ``source_tasks``: the downloader's role has no grant on them.

The ``source_`` prefix keeps the names apart from the apps' offline
downloads (``offline_downloads``).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, UUIDPrimaryKey, text_enum
from framehall.jobs.models import Job
from framehall.library.models import Library
from framehall.sources.capabilities import RightsBasis
from framehall.sources.downloads.model import DownloadState
from framehall.sources.subscriptions.jobtypes import MonitorAction
from framehall.sources.subscriptions.model import (
    ImportMode,
    ItemOrder,
    ItemState,
    SubscriptionKind,
)
from framehall.sources.tasktypes import SourceTaskKind
from framehall.users.models import USERNAME_MAX_LENGTH, User

PROVIDER_ID_MAX_LENGTH: Final = 40
EXTERNAL_ID_MAX_LENGTH: Final = 2048
TITLE_MAX_LENGTH: Final = 500
NAME_MAX_LENGTH: Final = 200
PATH_MAX_LENGTH: Final = 4096
CODE_MAX_LENGTH: Final = 64
ACTIVE_STATES: Final = (
    DownloadState.QUEUED,
    DownloadState.RUNNING,
    DownloadState.PAUSED,
    DownloadState.RETRY_SCHEDULED,
)
ACTIVE_WHERE: Final = "state IN ('queued', 'running', 'paused', 'retry_scheduled')"


def target_key(provider_id: str, external_id: str, destination_root: str) -> str:
    """The hex digest behind ``Download.idempotency_key``."""
    text_value = "\0".join((provider_id, external_id, destination_root))
    return hashlib.sha256(text_value.encode("utf-8")).hexdigest()


def item_key(external_id: str) -> str:
    """The hex digest that keys a subscription's item (ids can be URLs)."""
    return hashlib.sha256(external_id.encode("utf-8")).hexdigest()


_PROVIDER_ID_CHECK: Final = f"provider_id ~ '^[a-z][a-z0-9-]{{1,{PROVIDER_ID_MAX_LENGTH - 1}}}$'"


class SourceProvider(Base):
    __tablename__ = "source_providers"
    __table_args__ = (
        CheckConstraint(
            f"provider_id ~ '^[a-z][a-z0-9-]{{1,{PROVIDER_ID_MAX_LENGTH - 1}}}$'",
            name="provider_id_format",
        ),
    )

    provider_id: Mapped[str] = mapped_column(String(PROVIDER_ID_MAX_LENGTH), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SourceDownload(UUIDPrimaryKey, Base):
    """One download from a provider into a destination folder.

    ``destination_root`` is the resolved folder the file goes to: the
    downloads folder, or an import root inside a library (``library_id``).
    ``target_stem`` is the rendered file name template (folders and name,
    without extension); ``relative_path`` is where the file ended up.
    """

    __tablename__ = "source_downloads"
    __table_args__ = (
        CheckConstraint(
            f"char_length(external_id) BETWEEN 1 AND {EXTERNAL_ID_MAX_LENGTH}",
            name="external_id_length",
        ),
        CheckConstraint(
            f"char_length(title) BETWEEN 1 AND {TITLE_MAX_LENGTH}", name="title_length"
        ),
        CheckConstraint(
            "left(destination_root, 1) = '/'"
            f" AND char_length(destination_root) <= {PATH_MAX_LENGTH}",
            name="destination_root_absolute",
        ),
        CheckConstraint(
            f"char_length(target_stem) BETWEEN 1 AND {PATH_MAX_LENGTH}"
            " AND left(target_stem, 1) <> '/'",
            name="target_stem_relative",
        ),
        CheckConstraint(
            f"relative_path IS NULL OR (char_length(relative_path) <= {PATH_MAX_LENGTH}"
            " AND left(relative_path, 1) <> '/')",
            name="relative_path_relative",
        ),
        CheckConstraint("priority BETWEEN 0 AND 2", name="priority_range"),
        CheckConstraint(
            "attempts >= 0 AND failures >= 0 AND failures <= attempts", name="counters"
        ),
        CheckConstraint(
            "bytes_done >= 0 AND (bytes_total IS NULL OR bytes_total >= 0)"
            " AND (expected_bytes IS NULL OR expected_bytes >= 0)",
            name="sizes",
        ),
        CheckConstraint(
            "(rights_basis IS NULL) = (rights_recorded_at IS NULL)", name="rights_recorded"
        ),
        CheckConstraint(
            "state <> 'running' OR (started_at IS NOT NULL AND deadline_at IS NOT NULL)",
            name="running_started",
        ),
        CheckConstraint(
            "state <> 'retry_scheduled' OR next_attempt_at IS NOT NULL", name="retry_time"
        ),
        CheckConstraint(
            "(failure_code IS NULL) = (failure_retryable IS NULL)", name="failure_complete"
        ),
        CheckConstraint("target_key ~ '^[0-9a-f]{64}$'", name="target_key_format"),
        # One unfinished download per item and destination: partial files are
        # keyed by them (``Download.target``). The key is a hash, because
        # external ids (URLs) and paths are too long for a btree index.
        Index(
            "uq_source_downloads_active_target",
            "target_key",
            unique=True,
            postgresql_where=text(ACTIVE_WHERE),
        ),
        Index("ix_source_downloads_state_priority", "state", "priority", "created_at"),
    )

    provider_id: Mapped[str] = mapped_column(String(PROVIDER_ID_MAX_LENGTH))
    external_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    destination_root: Mapped[str] = mapped_column(Text)
    # SHA-256 of (provider_id, external_id, destination_root): ``target_key``.
    target_key: Mapped[str] = mapped_column(String(64))
    library_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Library.id, ondelete="SET NULL"), index=True
    )
    target_stem: Mapped[str] = mapped_column(Text)
    relative_path: Mapped[str | None] = mapped_column(Text)
    options: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    rights_basis: Mapped[RightsBasis | None] = mapped_column(
        text_enum(RightsBasis, name="rights_basis")
    )
    rights_recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(User.id, ondelete="SET NULL"), index=True
    )
    rights_recorded_at: Mapped[datetime | None]
    # Kept when the user is deleted, so the record of who decided survives (DJ-6).
    rights_recorded_by_name: Mapped[str | None] = mapped_column(String(USERNAME_MAX_LENGTH))
    priority: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    state: Mapped[DownloadState] = mapped_column(
        text_enum(DownloadState, name="state"),
        default=DownloadState.QUEUED,
        server_default="queued",
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expected_bytes: Mapped[int | None] = mapped_column(BigInteger)
    bytes_done: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    bytes_total: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    started_at: Mapped[datetime | None]
    deadline_at: Mapped[datetime | None]
    next_attempt_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    failure_code: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    failure_reason: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    failure_retryable: Mapped[bool | None] = mapped_column(Boolean)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL"), index=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(User.id, ondelete="SET NULL"), index=True
    )
    # The subscription that created the download (security note SUB-2),
    # for the record only: the downloader's role may update this table, so
    # Core decides nothing from it (SC-6; the cycle counts through its items).
    # Checked at commit: deleting a user removes their subscriptions and,
    # in the same statement, sets ``created_by_user_id`` and
    # ``rights_recorded_by_user_id`` to NULL here. The second of those
    # updates would otherwise check ``subscription_id`` against a
    # subscription already deleted, before its own SET NULL has run.
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "source_subscriptions.id",
            ondelete="SET NULL",
            deferrable=True,
            initially="DEFERRED",
        ),
        index=True,
    )
    # The other language version this download was joined with into one file
    # (docs/sources/LANGUAGE_VERSIONS.md). Set on both rows when the pair is
    # claimed, before the join runs; both then share ``relative_path``. The
    # downloader writes it, so Core shows it only as an id (PJ-1).
    joined_with_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_downloads.id", ondelete="SET NULL"), index=True
    )


class SourceImportRoot(Base):
    """The folder Core sees at an import root (security note IR-10).

    Docker follows a link in a bind mount's source when a container starts,
    so whoever can write the media share could swap an import root for a
    link and give the downloader another host folder at its next start.
    Core, which mounts the media root read-only and so sees the link
    itself, records the device and inode of the real folder whenever it
    accepts a download into the root; the downloader compares them with its
    own descriptor of the root before it writes anything there. Written by
    Core only. Device and inode numbers are unsigned 64-bit values.
    """

    __tablename__ = "source_import_roots"
    __table_args__ = (
        CheckConstraint(
            f"left(path, 1) = '/' AND char_length(path) <= {PATH_MAX_LENGTH}",
            name="path_absolute",
        ),
        CheckConstraint("device >= 0 AND inode >= 0", name="identity"),
    )

    path: Mapped[str] = mapped_column(Text, primary_key=True)
    device: Mapped[Decimal] = mapped_column(Numeric(20, 0))
    inode: Mapped[Decimal] = mapped_column(Numeric(20, 0))
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SourceTask(UUIDPrimaryKey, Base):
    """A lookup or index refresh that a user started (security note S9-1).

    Written by Core only: the downloader's role has no grant on it. Who
    started a task and when come from here, never from its job, which the
    downloader may change. They decide who may read the result, the limits
    on unfinished lookups, the minimum time between refreshes, and which
    items a download may be created from.
    """

    __tablename__ = "source_tasks"
    __table_args__ = (
        CheckConstraint(
            f"provider_id ~ '^[a-z][a-z0-9-]{{1,{PROVIDER_ID_MAX_LENGTH - 1}}}$'",
            name="provider_id_format",
        ),
        Index("ix_source_tasks_user_id_created_at", "user_id", "created_at"),
        Index("ix_source_tasks_created_at", "created_at"),
    )

    kind: Mapped[SourceTaskKind] = mapped_column(text_enum(SourceTaskKind, name="kind"))
    provider_id: Mapped[str] = mapped_column(String(PROVIDER_ID_MAX_LENGTH))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"))
    # The job is the downloader's; the task outlives it (a lost job reads as failed).
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SourceSubscription(UUIDPrimaryKey, Base):
    """A watched playlist, channel or saved search (WP-S6).

    Written by Core only (the API and the ``sources.subscriptions`` cycle in
    the worker); the downloader's role has no grant on it. ``job_id`` is the
    subscription's open monitor job, ``job_action`` what it was asked to
    do: Core reads only that job's result (security note SUB-3).
    ``destination`` is the requested folder (``NULL``: the downloads
    folder); it is checked again for every download. A rights basis is
    recorded with the user and the database time (SUB-2). The owner's
    account decides whether the subscription runs (SUB-1): deleting it
    deletes the subscription, its downloads stay.
    """

    __tablename__ = "source_subscriptions"
    __table_args__ = (
        CheckConstraint(_PROVIDER_ID_CHECK, name="provider_id_format"),
        CheckConstraint(f"char_length(name) BETWEEN 1 AND {NAME_MAX_LENGTH}", name="name_length"),
        CheckConstraint(
            "(kind = 'search') = (search IS NOT NULL) AND (kind = 'search') = (url IS NULL)",
            name="source_given",
        ),
        CheckConstraint(
            f"url IS NULL OR char_length(url) BETWEEN 1 AND {EXTERNAL_ID_MAX_LENGTH}",
            name="url_length",
        ),
        CheckConstraint("(import_mode = 'new') = (since IS NOT NULL)", name="since_for_new"),
        CheckConstraint("interval_minutes BETWEEN 60 AND 10080", name="interval_range"),
        CheckConstraint("max_entries BETWEEN 1 AND 5000", name="max_entries_range"),
        CheckConstraint(
            "destination IS NULL OR (left(destination, 1) = '/'"
            f" AND char_length(destination) <= {PATH_MAX_LENGTH})",
            name="destination_absolute",
        ),
        CheckConstraint(
            f"char_length(filename_template) BETWEEN 1 AND {PATH_MAX_LENGTH}",
            name="filename_template_length",
        ),
        CheckConstraint("priority BETWEEN 0 AND 2", name="priority_range"),
        CheckConstraint(
            "(rights_basis IS NULL) = (rights_recorded_at IS NULL)", name="rights_recorded"
        ),
        CheckConstraint("checks >= 0 AND failures >= 0", name="counters"),
        CheckConstraint("job_id IS NULL OR job_action IS NOT NULL", name="job_action_given"),
        Index("ix_source_subscriptions_enabled_next_check_at", "enabled", "next_check_at"),
    )

    provider_id: Mapped[str] = mapped_column(String(PROVIDER_ID_MAX_LENGTH))
    kind: Mapped[SubscriptionKind] = mapped_column(text_enum(SubscriptionKind, name="kind"))
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH))
    url: Mapped[str | None] = mapped_column(Text)
    search: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # The listing's own title, as the last check read it (cleaned).
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX_LENGTH))
    import_mode: Mapped[ImportMode] = mapped_column(text_enum(ImportMode, name="import_mode"))
    since: Mapped[date | None]
    item_order: Mapped[ItemOrder] = mapped_column(text_enum(ItemOrder, name="item_order"))
    interval_minutes: Mapped[int] = mapped_column(Integer)
    max_entries: Mapped[int] = mapped_column(Integer)
    destination: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    options: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    filename_template: Mapped[str] = mapped_column(Text)
    rights_basis: Mapped[RightsBasis | None] = mapped_column(
        text_enum(RightsBasis, name="rights_basis")
    )
    rights_recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(User.id, ondelete="SET NULL"), index=True
    )
    rights_recorded_by_name: Mapped[str | None] = mapped_column(String(USERNAME_MAX_LENGTH))
    rights_recorded_at: Mapped[datetime | None]
    enabled: Mapped[bool] = mapped_column(Boolean)
    # Why the cycle stopped it (``owner_lost``); cleared when it is enabled again.
    paused_reason: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Successful listings so far; an item remembers the one that first listed it.
    checks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_check_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_checked_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    check_requested_at: Mapped[datetime | None]
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL"), index=True
    )
    job_action: Mapped[MonitorAction | None] = mapped_column(
        text_enum(MonitorAction, name="job_action")
    )


class SourceSubscriptionItem(UUIDPrimaryKey, Base):
    """An item a subscription's listing showed, and what became of it.

    Texts are cleaned and cut before they are stored (SUB-3). ``position``
    is the place in the latest listing that had the item; ``first_check``
    the number of the check that first listed it (import mode ``future``).
    ``resolve_job_id`` is the monitor job asked for the item's details:
    only an answer from that job is accepted.
    """

    __tablename__ = "source_subscription_items"
    __table_args__ = (
        CheckConstraint(
            f"char_length(external_id) BETWEEN 1 AND {EXTERNAL_ID_MAX_LENGTH}",
            name="external_id_length",
        ),
        CheckConstraint("item_key ~ '^[0-9a-f]{64}$'", name="item_key_format"),
        CheckConstraint(
            f"char_length(url) BETWEEN 1 AND {EXTERNAL_ID_MAX_LENGTH}", name="url_length"
        ),
        CheckConstraint("position IS NULL OR position >= 1", name="position_positive"),
        CheckConstraint("first_check >= 1", name="first_check_positive"),
        CheckConstraint("(state = 'skipped') = (skip_reason IS NOT NULL)", name="skip_reason"),
        CheckConstraint("state <> 'queued' OR queued_at IS NOT NULL", name="queued_time"),
        Index(
            "uq_source_subscription_items_subscription_id_item_key",
            "subscription_id",
            "item_key",
            unique=True,
        ),
        Index("ix_source_subscription_items_subscription_id_state", "subscription_id", "state"),
    )

    subscription_id: Mapped[uuid.UUID] = mapped_column(
        # Named here: the conventional name is longer than PostgreSQL allows.
        ForeignKey(
            SourceSubscription.id,
            ondelete="CASCADE",
            name="fk_source_subscription_items_subscription_id",
        )
    )
    external_id: Mapped[str] = mapped_column(Text)
    item_key: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX_LENGTH))
    published_at: Mapped[datetime | None]
    position: Mapped[int | None] = mapped_column(Integer)
    listed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    first_check: Mapped[int] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    state: Mapped[ItemState] = mapped_column(text_enum(ItemState, name="state"))
    skip_reason: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    # The administrator's pick: True downloads, False skips, NULL follows the rules.
    picked: Mapped[bool | None] = mapped_column(Boolean)
    unavailable_since: Mapped[datetime | None]
    # Why an item is unavailable or skipped: an availability, download permission
    # or provider error code.
    detail: Mapped[str | None] = mapped_column(String(CODE_MAX_LENGTH))
    retry_at: Mapped[datetime | None]
    resolve_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL"), index=True
    )
    download_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(SourceDownload.id, ondelete="SET NULL"), index=True
    )
    queued_at: Mapped[datetime | None]
