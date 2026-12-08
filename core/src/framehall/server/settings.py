"""Server settings that administrators change at runtime (WP-B7).

The single ``server_settings`` row stores only the values an administrator
set; everything else has its default. The defaults come from the process
configuration where one exists (``FRAMEHALL_SERVER_NAME``), so an installation
that never opens the settings keeps behaving as configured. Every change
needs the version the administrator saw (``409 settings_version_conflict``
otherwise), is validated as a whole, audited with the old and new values
(``settings.changed``, AUTH_REQUIREMENTS AU-1) and announced to signed-in
clients (``settings.updated``).

A stored value that this version of FRAMEHALL cannot read (written by a newer
version, say) is ignored: its default applies and a warning is logged.

None of these settings is a security setting yet. One that is (SE-7) will
need a recently entered password and SUPERADMIN.
"""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any, Final

import structlog
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.auth.service import RequestOrigin
from framehall.config import Settings
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import SETTINGS_UPDATED
from framehall.server.audit import record_audit_event
from framehall.server.models import ServerSettingsRecord
from framehall.users.models import UserRole

log = structlog.get_logger(__name__)

SERVER_NAME_MAX_LENGTH: Final = 100
# Control, format, separator and private characters do not belong in a name
# that every client shows (the same rule as device and track names).
_REFUSED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs"})
_ROLE_ORDER: Final = tuple(UserRole)


def _plain_name(value: str) -> str:
    if any(unicodedata.category(char) in _REFUSED_CATEGORIES for char in value):
        msg = "the name contains control or invisible characters"
        raise ValueError(msg)
    collapsed = " ".join(value.split())
    if not collapsed:
        msg = "the name is empty"
        raise ValueError(msg)
    return collapsed


def _role_set(value: list[UserRole]) -> list[UserRole]:
    return sorted(set(value), key=_ROLE_ORDER.index)


ServerName = Annotated[
    str,
    Field(max_length=SERVER_NAME_MAX_LENGTH, description="Shown by every client and the setup."),
    AfterValidator(_plain_name),
]
Roles = Annotated[
    list[UserRole],
    Field(
        max_length=len(UserRole),
        description="Roles whose accounts may download items for offline use.",
    ),
    AfterValidator(_role_set),
]


class SettingsValues(BaseModel):
    """Every setting with the value in effect."""

    server_name: ServerName
    download_roles: Roles


class SettingsChanges(BaseModel):
    """Settings to change; a setting left out stays, ``null`` returns it to its default."""

    model_config = ConfigDict(extra="forbid")

    server_name: ServerName | None = None
    download_roles: Roles | None = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The `version` the change is based on.")
    settings: SettingsChanges


class SettingsOut(BaseModel):
    version: int = Field(description="Grows by one with every change.")
    updated_at: datetime
    updated_by: uuid.UUID | None = Field(description="Who changed them last; `null` if nobody.")
    settings: SettingsValues
    defaults: SettingsValues = Field(description="What each setting is when it is not set.")
    customised: list[str] = Field(description="Settings set by an administrator.")


class SettingsVersionConflictError(AppError):
    def __init__(self, current: int) -> None:
        super().__init__(
            409,
            "settings_version_conflict",
            "The settings were changed in the meantime. Load them again.",
            extensions={"version": current},
        )


def defaults(config: Settings) -> SettingsValues:
    return SettingsValues(server_name=config.server_name, download_roles=list(UserRole))


def _stored(document: dict[str, Any]) -> dict[str, Any]:
    """The readable values of ``document``, each checked on its own."""
    readable: dict[str, Any] = {}
    for name in SettingsChanges.model_fields:
        if document.get(name) is None:
            continue
        try:
            value = SettingsChanges.model_validate({name: document[name]})
        except ValidationError:
            log.warning("server_setting_unreadable", setting=name)
            continue
        readable[name] = getattr(value, name)
    unknown = sorted(set(document) - set(SettingsChanges.model_fields))
    if unknown:
        log.warning("server_settings_unknown", settings=unknown)
    return readable


def effective(record: ServerSettingsRecord, config: Settings) -> SettingsValues:
    return defaults(config).model_copy(update=_stored(record.document))


def describe(record: ServerSettingsRecord, config: Settings) -> SettingsOut:
    return SettingsOut(
        version=record.version,
        updated_at=record.updated_at,
        updated_by=record.updated_by,
        settings=effective(record, config),
        defaults=defaults(config),
        customised=sorted(_stored(record.document)),
    )


async def load(db: AsyncSession, *, for_update: bool = False) -> ServerSettingsRecord:
    query = select(ServerSettingsRecord)
    if for_update:
        query = query.with_for_update()
    record = await db.scalar(query)
    if record is None:  # pragma: no cover - the migration creates the row
        msg = "the server_settings row is missing; run `framehall migrate`"
        raise RuntimeError(msg)
    return record


async def current(db: AsyncSession, config: Settings) -> SettingsValues:
    return effective(await load(db), config)


async def server_name(db: AsyncSession, config: Settings) -> str:
    """The server's name as set by an administrator, else as configured."""
    return (await current(db, config)).server_name


async def public_server_name(db: AsyncSession, config: Settings) -> str:
    """``server_name`` for the public system info: the configured name when the
    database cannot be read, so clients still recognise the server."""
    try:
        return await server_name(db, config)
    except (SQLAlchemyError, OSError) as error:
        log.warning("server_name_unavailable", error=type(error).__name__)
        return config.server_name


async def update(
    db: AsyncSession,
    principal: Principal,
    config: Settings,
    body: SettingsUpdate,
    origin: RequestOrigin,
) -> ServerSettingsRecord:
    """Apply ``body`` if it is based on the current version. The caller commits."""
    record = await load(db, for_update=True)
    if record.version != body.version:
        raise SettingsVersionConflictError(record.version)
    before = effective(record, config)
    # Values this version cannot read stay as they are.
    document = dict(record.document)
    for name in body.settings.model_fields_set:
        value = getattr(body.settings, name)
        if value is None:
            document.pop(name, None)
        else:
            document[name] = body.settings.model_dump(mode="json", include={name})[name]
    if document == record.document:
        return record
    record.document = document
    record.version += 1
    record.updated_by = principal.user_id
    after = effective(record, config)
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    changed = sorted(name for name in new if old[name] != new[name])
    record_audit_event(
        db,
        "settings.changed",
        actor_user_id=principal.user_id,
        target_type="server_settings",
        target_id=record.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details={
            "version": record.version,
            "changes": {name: {"old": old[name], "new": new[name]} for name in changed},
            "customised": sorted(_stored(document)),
        },
    )
    publish_after_commit(
        db,
        Event(
            SETTINGS_UPDATED,
            {"version": record.version, "settings": changed},
            Audience(signed_in=True),
        ),
    )
    await db.flush()
    return record


async def downloads_allowed(db: AsyncSession, config: Settings, role: UserRole) -> bool:
    return role in (await current(db, config)).download_roles
