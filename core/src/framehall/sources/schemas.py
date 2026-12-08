"""Request and response bodies of the Source Manager API (``router``)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from framehall.sources.capabilities import (
    DownloadDecision,
    DownloadReason,
    DownloadRules,
    RightsBasis,
)
from framehall.sources.downloads.model import DownloadState, Priority
from framehall.sources.downloads.service import MAX_OPTIONS, OPTION_MAX_LENGTH
from framehall.sources.downloads.templates import DEFAULT_TEMPLATE
from framehall.sources.models import (
    MAX_REMOTE_URL_LENGTH,
    Availability,
    ItemKind,
    RemoteItem,
)
from framehall.sources.registry import CONFIRMATION_FIELDS, ProviderStatus
from framehall.sources.subscriptions.jobtypes import DEFAULT_MAX_ENTRIES, MAX_ENTRIES
from framehall.sources.subscriptions.model import (
    DEFAULT_INTERVAL,
    MAX_INTERVAL,
    MIN_INTERVAL,
    URL_KINDS,
    ImportMode,
    ItemOrder,
    ItemState,
    SubscriptionKind,
)
from framehall.sources.tables import (
    NAME_MAX_LENGTH,
    SourceDownload,
    SourceSubscription,
    SourceSubscriptionItem,
)
from framehall.sources.tasks import SourceTaskState, TaskView
from framehall.sources.tasktypes import (
    CURSOR_MAX,
    EXTERNAL_ID_MAX,
    PROVIDER_ID_PATTERN,
    SourceRefreshResult,
    SourceSearchTerms,
    SourceSelfTestResult,
    SourceTaskKind,
)

MAX_CONFIG_KEYS = 50
TEMPLATE_MAX_LENGTH = 500
PATH_MAX_LENGTH = 4096

PRIORITY_NAMES: dict[Priority, Literal["low", "normal", "high"]] = {
    Priority.LOW: "low",
    Priority.NORMAL: "normal",
    Priority.HIGH: "high",
}
PRIORITIES = {name: priority for priority, name in PRIORITY_NAMES.items()}


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Providers


class SourceDownloadRulesOut(BaseModel):
    """When the provider's items may be downloaded at all."""

    own_storage: bool
    open_licenses: list[str]
    rights_bases: list[RightsBasis]
    private_copy: bool


class SourcePrivateCopyOut(BaseModel):
    """The administrator's confirmation that copies are for private use."""

    confirmed: bool
    confirmed_by: str | None
    confirmed_at: datetime | None
    server_country: str | None


class SourceProviderOut(BaseModel):
    id: str
    name: str
    description: str
    capabilities: list[str]
    enabled: bool
    configured: bool
    config: dict[str, Any] | None = Field(
        description="Current settings; secret settings are masked. The private-copy "
        "confirmation is shown in `private_copy` and changed only there."
    )
    config_schema: dict[str, Any] = Field(description="JSON Schema of the settings.")
    terms_url: str | None
    limitations: list[str]
    attribution: str | None
    downloads: SourceDownloadRulesOut
    private_copy: SourcePrivateCopyOut | None = Field(
        description="Only for providers with private copies."
    )

    @classmethod
    def of(cls, status: ProviderStatus, *, schema: dict[str, Any], rules: DownloadRules) -> Self:
        config = None if status.config is None else dict(status.config)
        private_copy = None
        if rules.private_copy:
            values = config or {}
            by, at = (values.get(name) for name in CONFIRMATION_FIELDS)
            private_copy = SourcePrivateCopyOut(
                confirmed=at is not None,
                confirmed_by=by,
                confirmed_at=at,
                server_country=values.get("server_country"),
            )
        if config is not None:
            for name in CONFIRMATION_FIELDS:
                config.pop(name, None)
        properties = schema.get("properties")
        if isinstance(properties, dict):
            schema = {
                **schema,
                "properties": {
                    key: value
                    for key, value in properties.items()
                    if key not in CONFIRMATION_FIELDS
                },
            }
        return cls(
            id=status.id,
            name=status.name,
            description=status.description,
            capabilities=[str(capability) for capability in status.capabilities],
            enabled=status.enabled,
            configured=status.configured,
            config=config,
            config_schema=schema,
            terms_url=status.terms_url,
            limitations=list(status.limitations),
            attribution=status.attribution,
            downloads=SourceDownloadRulesOut(
                own_storage=rules.own_storage,
                open_licenses=sorted(rules.open_licenses),
                rights_bases=sorted(rules.rights_bases),
                private_copy=rules.private_copy,
            ),
            private_copy=private_copy,
        )


ProviderConfigIn = Annotated[
    dict[str, Any],
    Field(
        max_length=MAX_CONFIG_KEYS,
        description="All settings of the provider; settings left out get their default, "
        "secret settings left out keep their stored value. Unknown settings are refused.",
    ),
]


class SourcePrivateCopyIn(_In):
    private_use: Literal[True] = Field(
        description="The administrator confirms that copies are made for private use only."
    )


# Lookups and tasks


class SourceUrlLookupIn(_In):
    kind: Literal["url"]
    url: str = Field(min_length=1, max_length=MAX_REMOTE_URL_LENGTH)


class SourceSearchLookupIn(_In):
    kind: Literal["search"]
    provider_id: str = Field(pattern=PROVIDER_ID_PATTERN)
    query: SourceSearchTerms
    cursor: str | None = Field(
        default=None, max_length=CURSOR_MAX, description="`next_cursor` of the previous page."
    )


SourceLookupIn = Annotated[SourceUrlLookupIn | SourceSearchLookupIn, Field(discriminator="kind")]


class SourceLicenseOut(BaseModel):
    name: str
    spdx_id: str | None
    attribution: str | None


class SourceDownloadCheckOut(BaseModel):
    """Whether the item may be downloaded without a rights basis, and why (not)."""

    permitted: bool
    reason: DownloadReason

    @classmethod
    def of(cls, decision: DownloadDecision) -> Self:
        return cls(permitted=decision.permitted, reason=decision.reason)


class SourceItemOut(BaseModel):
    external_id: str
    kind: ItemKind
    title: str
    description: str | None
    duration_seconds: float | None
    size_bytes: int | None
    published_at: datetime | None
    available_from: datetime | None
    available_until: datetime | None
    availability: Availability
    drm_protected: bool
    license: SourceLicenseOut | None
    channel: str | None
    series: str | None
    private_copy_eligible: bool
    download: SourceDownloadCheckOut

    @classmethod
    def of(cls, item: RemoteItem, decision: DownloadDecision) -> Self:
        license_out = None
        if item.license is not None:
            license_out = SourceLicenseOut(
                name=item.license.name,
                spdx_id=item.license.spdx_id,
                attribution=item.license.attribution,
            )
        return cls(
            external_id=item.external_id,
            kind=item.kind,
            title=item.title,
            description=item.description,
            duration_seconds=item.duration_seconds,
            size_bytes=item.size_bytes,
            published_at=item.published_at,
            available_from=item.available_from,
            available_until=item.available_until,
            availability=item.availability,
            drm_protected=item.drm_protected,
            license=license_out,
            channel=item.channel,
            series=item.series,
            private_copy_eligible=item.private_copy_eligible,
            download=SourceDownloadCheckOut.of(decision),
        )


class SourceTaskErrorOut(BaseModel):
    code: str
    reason: str | None = Field(
        default=None,
        description="Only for `item_unavailable`: `private`, `members_only`, `age_restricted`, "
        "`sign_in_required`, `geo_blocked`, `removed`, `not_yet_available` or `unsupported`; "
        "otherwise null.",
    )


class SourceTaskOut(BaseModel):
    """A lookup, self-test or index refresh. Poll until `state` is `succeeded`
    or `failed`."""

    id: uuid.UUID
    kind: SourceTaskKind
    provider_id: str
    state: SourceTaskState
    created_at: datetime
    created_by: uuid.UUID
    error: SourceTaskErrorOut | None = None
    items: list[SourceItemOut] | None = Field(
        default=None, description="URL lookups and searches, once succeeded."
    )
    next_cursor: str | None = None
    total: int | None = None
    self_test: SourceSelfTestResult | None = None
    refresh: SourceRefreshResult | None = None

    @classmethod
    def of(cls, task: TaskView, items: list[SourceItemOut] | None = None) -> Self:
        return cls(
            id=task.id,
            kind=task.kind,
            provider_id=task.provider_id,
            state=task.state,
            created_at=task.created_at,
            created_by=task.user_id,
            error=None
            if task.error_code is None
            else SourceTaskErrorOut(code=task.error_code, reason=task.error_reason),
            items=items,
            next_cursor=task.next_cursor,
            total=task.total,
            self_test=task.self_test,
            refresh=task.refresh,
        )


# Destinations


class SourceDestinationOut(BaseModel):
    path: str
    kind: Literal["downloads", "library"]
    library_id: uuid.UUID | None
    library_name: str | None
    usable: bool
    problem: str | None = Field(
        description="Why an import root cannot be used now (an `invalid_destination` reason)."
    )


# Downloads


class SourceDownloadIn(_In):
    task_id: uuid.UUID = Field(
        description="A finished URL lookup or search of the caller, at most one hour old."
    )
    external_id: str = Field(min_length=1, max_length=EXTERNAL_ID_MAX)
    destination: str | None = Field(
        default=None,
        max_length=PATH_MAX_LENGTH,
        description="`path` of a destination; the downloads folder when left out.",
    )
    priority: Literal["low", "normal", "high"] = "normal"
    rights_basis: RightsBasis | None = Field(
        default=None,
        description="Why a copy may be stored, recorded with your user name and the time.",
    )
    options: dict[
        Annotated[str, Field(min_length=1, max_length=OPTION_MAX_LENGTH)],
        Annotated[str, Field(max_length=OPTION_MAX_LENGTH)],
    ] = Field(default_factory=dict, max_length=MAX_OPTIONS)
    filename_template: str = Field(
        default=DEFAULT_TEMPLATE, min_length=1, max_length=TEMPLATE_MAX_LENGTH
    )


class SourceFailureOut(BaseModel):
    code: str
    reason: str | None
    retryable: bool


class SourceDownloadOut(BaseModel):
    id: uuid.UUID
    provider_id: str
    external_id: str
    title: str
    state: DownloadState
    priority: Literal["low", "normal", "high"]
    destination: str
    library_id: uuid.UUID | None
    relative_path: str | None
    bytes_done: int
    bytes_total: int | None
    expected_bytes: int | None
    attempts: int
    failures: int
    failure: SourceFailureOut | None
    rights_basis: RightsBasis | None
    rights_recorded_by: str | None
    rights_recorded_at: datetime | None
    options: dict[str, str]
    created_at: datetime
    created_by: uuid.UUID | None
    subscription_id: uuid.UUID | None = Field(
        description="The subscription that created the download, while it exists."
    )
    joined_with_id: uuid.UUID | None = Field(
        default=None,
        description="The other language version of the same broadcast, joined with this "
        "download into one file (both then have the same `relative_path`).",
    )
    started_at: datetime | None
    next_attempt_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def of(cls, row: SourceDownload, *, joined_with_id: uuid.UUID | None = None) -> Self:
        """``joined_with_id`` only as :func:`joined_partners` confirms it (PJ-1)."""
        failure = None
        if row.failure_code is not None:
            failure = SourceFailureOut(
                code=row.failure_code,
                reason=row.failure_reason,
                retryable=bool(row.failure_retryable),
            )
        return cls(
            id=row.id,
            provider_id=row.provider_id,
            external_id=row.external_id,
            title=row.title,
            state=row.state,
            priority=PRIORITY_NAMES[Priority(row.priority)],
            destination=row.destination_root,
            library_id=row.library_id,
            relative_path=row.relative_path,
            bytes_done=row.bytes_done,
            bytes_total=row.bytes_total,
            expected_bytes=row.expected_bytes,
            attempts=row.attempts,
            failures=row.failures,
            failure=failure,
            rights_basis=row.rights_basis,
            rights_recorded_by=row.rights_recorded_by_name,
            rights_recorded_at=row.rights_recorded_at,
            options={str(key): str(value) for key, value in (row.options or {}).items()},
            created_at=row.created_at,
            created_by=row.created_by_user_id,
            subscription_id=row.subscription_id,
            joined_with_id=joined_with_id,
            started_at=row.started_at,
            next_attempt_at=row.next_attempt_at,
            finished_at=row.finished_at,
        )


# Subscriptions


def _plain_name(value: str) -> str:
    """One line of printable text: no control, format or direction characters."""
    if not value.strip() or any(not char.isprintable() for char in value):
        msg = "use one line of printable characters"
        raise ValueError(msg)
    return value.strip()


SubscriptionName = Annotated[
    str, Field(min_length=1, max_length=NAME_MAX_LENGTH), AfterValidator(_plain_name)
]
Options = dict[
    Annotated[str, Field(min_length=1, max_length=OPTION_MAX_LENGTH)],
    Annotated[str, Field(max_length=OPTION_MAX_LENGTH)],
]
_MIN_MINUTES = int(MIN_INTERVAL.total_seconds() // 60)
_MAX_MINUTES = int(MAX_INTERVAL.total_seconds() // 60)
_DEFAULT_MINUTES = int(DEFAULT_INTERVAL.total_seconds() // 60)


def _check_since(mode: ImportMode | None, since: date | None) -> None:
    if mode is not None and (mode is ImportMode.NEW) != (since is not None):
        msg = "`since` is required with the mode `new` and only allowed with it"
        raise ValueError(msg)


class SourceSubscriptionIn(_In):
    provider_id: str = Field(pattern=PROVIDER_ID_PATTERN)
    kind: SubscriptionKind
    url: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_REMOTE_URL_LENGTH,
        description="The playlist or channel (kinds `playlist` and `channel`).",
    )
    query: SourceSearchTerms | None = Field(
        default=None, description="The saved search (kind `search`)."
    )
    name: SubscriptionName
    import_mode: ImportMode
    since: date | None = Field(
        default=None, description="Mode `new`: the first publication day downloaded."
    )
    item_order: ItemOrder = ItemOrder.LISTING
    interval_minutes: int = Field(default=_DEFAULT_MINUTES, ge=_MIN_MINUTES, le=_MAX_MINUTES)
    max_entries: int = Field(default=DEFAULT_MAX_ENTRIES, ge=1, le=MAX_ENTRIES)
    destination: str | None = Field(
        default=None,
        max_length=PATH_MAX_LENGTH,
        description="`path` of a destination; the downloads folder when left out.",
    )
    priority: Literal["low", "normal", "high"] = "normal"
    options: Options = Field(default_factory=dict, max_length=MAX_OPTIONS)
    filename_template: str = Field(
        default=DEFAULT_TEMPLATE, min_length=1, max_length=TEMPLATE_MAX_LENGTH
    )
    rights_basis: RightsBasis | None = Field(
        default=None,
        description="Why copies may be stored, recorded with your user name and the time; "
        "the subscription's downloads carry it.",
    )
    enabled: bool = True

    @model_validator(mode="after")
    def _source_and_rules(self) -> Self:
        if self.kind in URL_KINDS and (self.url is None or self.query is not None):
            msg = "playlists and channels take a `url` and no `query`"
            raise ValueError(msg)
        if self.kind is SubscriptionKind.SEARCH and (self.query is None or self.url is not None):
            msg = "searches take a `query` and no `url`"
            raise ValueError(msg)
        _check_since(self.import_mode, self.since)
        return self


class SourceSubscriptionPatch(_In):
    """Only the fields given change. Giving `rights_basis` records it anew
    with your user name and the time (`null` removes it)."""

    name: SubscriptionName | None = None
    import_mode: ImportMode | None = None
    since: date | None = None
    item_order: ItemOrder | None = None
    interval_minutes: int | None = Field(default=None, ge=_MIN_MINUTES, le=_MAX_MINUTES)
    max_entries: int | None = Field(default=None, ge=1, le=MAX_ENTRIES)
    destination: str | None = Field(default=None, max_length=PATH_MAX_LENGTH)
    priority: Literal["low", "normal", "high"] | None = None
    options: Options | None = Field(default=None, max_length=MAX_OPTIONS)
    filename_template: str | None = Field(
        default=None, min_length=1, max_length=TEMPLATE_MAX_LENGTH
    )
    rights_basis: RightsBasis | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def _no_null_settings(self) -> Self:
        nullable = {"since", "destination", "rights_basis"}
        for name in self.model_fields_set - nullable:
            if getattr(self, name) is None:
                msg = f"`{name}` cannot be null"
                raise ValueError(msg)
        return self


class SourceSubscriptionOut(BaseModel):
    id: uuid.UUID
    provider_id: str
    kind: SubscriptionKind
    url: str | None
    query: SourceSearchTerms | None
    name: str
    title: str | None = Field(description="The listing's own title, from the last check.")
    import_mode: ImportMode
    since: date | None
    item_order: ItemOrder
    interval_minutes: int
    max_entries: int
    destination: str | None
    priority: Literal["low", "normal", "high"]
    options: dict[str, str]
    filename_template: str
    rights_basis: RightsBasis | None
    rights_recorded_by: str | None
    rights_recorded_at: datetime | None
    enabled: bool
    paused_reason: str | None = Field(
        description="`owner_lost`: the owner's account was disabled or lost the permission."
    )
    owner: uuid.UUID
    created_at: datetime
    updated_at: datetime
    checks: int = Field(description="Successful checks so far.")
    last_checked_at: datetime | None
    next_check_at: datetime
    last_error: str | None = Field(description="Error code of the last check or download.")
    checking: bool = Field(description="A check or item lookup is under way.")
    items: dict[ItemState, int] = Field(description="Number of items in each state.")

    @classmethod
    def of(cls, row: SourceSubscription, counts: dict[ItemState, int]) -> Self:
        return cls(
            id=row.id,
            provider_id=row.provider_id,
            kind=row.kind,
            url=row.url,
            query=None if row.search is None else SourceSearchTerms.model_validate(row.search),
            name=row.name,
            title=row.title,
            import_mode=row.import_mode,
            since=row.since,
            item_order=row.item_order,
            interval_minutes=row.interval_minutes,
            max_entries=row.max_entries,
            destination=row.destination,
            priority=PRIORITY_NAMES[Priority(row.priority)],
            options={str(key): str(value) for key, value in (row.options or {}).items()},
            filename_template=row.filename_template,
            rights_basis=row.rights_basis,
            rights_recorded_by=row.rights_recorded_by_name,
            rights_recorded_at=row.rights_recorded_at,
            enabled=row.enabled,
            paused_reason=row.paused_reason,
            owner=row.user_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            checks=row.checks,
            last_checked_at=row.last_checked_at,
            next_check_at=row.next_check_at,
            last_error=row.last_error,
            checking=row.job_action is not None,
            items={state: counts.get(state, 0) for state in ItemState},
        )


class SourceSubscriptionItemOut(BaseModel):
    """An item a check listed. Carries no link: clients load nothing from
    the provider (S9-2)."""

    id: uuid.UUID
    external_id: str
    title: str | None
    published_at: datetime | None
    position: int | None = Field(description="Place in the latest listing that had it.")
    listed: bool = Field(description="Whether the latest complete listing still has it.")
    first_seen_at: datetime
    last_seen_at: datetime
    state: ItemState
    skip_reason: str | None
    detail: str | None = Field(
        description="Why it is unavailable or skipped: an availability, permission or error code."
    )
    picked: bool | None = Field(
        description="Your pick: `true` downloads, `false` skips, `null` follows the rules."
    )
    download_id: uuid.UUID | None

    @classmethod
    def of(cls, row: SourceSubscriptionItem) -> Self:
        return cls(
            id=row.id,
            external_id=row.external_id,
            title=row.title,
            published_at=row.published_at,
            position=row.position,
            listed=row.listed,
            first_seen_at=row.first_seen_at,
            last_seen_at=row.last_seen_at,
            state=row.state,
            skip_reason=row.skip_reason,
            detail=row.detail,
            picked=row.picked,
            download_id=row.download_id,
        )
