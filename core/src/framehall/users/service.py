"""Account administration (WP-B3).

Rules enforced here, on the server:

- Who may change whom: ``framehall.auth.permissions.can_manage`` (ADMINs
  manage USER and CHILD accounts, SUPERADMINs every account), for the target
  account's current role and for any role being assigned.
- The last active SUPERADMIN cannot be demoted, disabled or deleted.
  Operations that could reduce the number of active SUPERADMINs take a
  transaction-level advisory lock, so two of them cannot race past the check.
- Disabling an account or resetting its password signs out all its sessions.
- Nobody disables their own account or resets their own password here: the
  own password changes through ``POST /auth/password``, which asks for the
  current one.
- New and reset passwords follow the password policy for the account's role.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.auth.models import SessionRevocationReason
from framehall.auth.passwords import check_password_policy, hash_password
from framehall.auth.permissions import Permission, can_manage
from framehall.auth.service import (
    RequestOrigin,
    require_recent_password,
    revoke_user_sessions,
)
from framehall.db.ids import uuid7
from framehall.events import Audience, Event, publish_after_commit
from framehall.events.types import ACCOUNT_UPDATED, SESSION_REVOKED, USERS_CHANGED
from framehall.profiles.hooks import make_child_profiles
from framehall.profiles.models import CHILD_DEFAULT_MAX_AGE_RATING, Profile
from framehall.server.audit import record_audit_event
from framehall.users.models import User, UserRole, normalize_username

# pg_advisory_xact_lock key for changes that may remove a SUPERADMIN.
SUPERADMIN_LOCK_KEY = 0x46485355  # "FHSU"
ADMIN_ROLES = frozenset({UserRole.SUPERADMIN, UserRole.ADMIN})


class UserNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "user_not_found", "No such user.")


class CannotManageUserError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "cannot_manage_user", "Your role cannot change this account.")


class RoleNotAssignableError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "role_not_assignable", "Your role cannot assign this role.")


class UsernameTakenError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "username_taken", "This username is already in use.")


class LastSuperadminError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "last_superadmin",
            "This is the last active SUPERADMIN; promote another account first.",
        )


class CannotDeleteSelfError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "cannot_delete_self", "You cannot delete your own account.")


class OwnAccountError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "own_account",
            "You cannot disable your own account or reset your own password here; "
            "change your password with POST /api/v1/auth/password.",
        )


def _announce_user_change(db: AsyncSession, user_id: uuid.UUID, change: str) -> None:
    """``users.changed`` to the sockets of everyone who may list accounts."""
    publish_after_commit(
        db,
        Event(
            USERS_CHANGED,
            {"user_id": user_id, "change": change},
            Audience.with_permission(Permission.USERS_READ),
        ),
    )


def _now() -> datetime:
    return datetime.now(UTC)


async def get_user(db: AsyncSession, user_id: uuid.UUID, *, for_update: bool = False) -> User:
    """Load an account; ``for_update`` locks the row and reloads it from the database."""
    user = await db.get(
        User, user_id, with_for_update=for_update or None, populate_existing=for_update
    )
    if user is None:
        raise UserNotFoundError
    return user


async def list_users(
    db: AsyncSession, *, limit: int, after: uuid.UUID | None, role: UserRole | None
) -> list[User]:
    """Users ordered by id (creation time); returns up to ``limit + 1`` rows."""
    statement = select(User).order_by(User.id).limit(limit + 1)
    if after is not None:
        statement = statement.where(User.id > after)
    if role is not None:
        statement = statement.where(User.role == role)
    return list((await db.scalars(statement)).all())


def ensure_can_manage(actor: Principal, target: User) -> None:
    if not can_manage(actor.role, target.role):
        raise CannotManageUserError


async def _ensure_other_active_superadmin(db: AsyncSession, target: User) -> None:
    """Raise unless an active SUPERADMIN other than ``target`` exists. Takes the lock."""
    await db.execute(select(func.pg_advisory_xact_lock(SUPERADMIN_LOCK_KEY)))
    others = await db.scalar(
        select(func.count())
        .select_from(User)
        .where(
            User.role == UserRole.SUPERADMIN,
            User.disabled_at.is_(None),
            User.id != target.id,
        )
    )
    if not others:
        raise LastSuperadminError


def _is_active_superadmin(user: User) -> bool:
    return user.role == UserRole.SUPERADMIN and not user.is_disabled


async def create_user(
    db: AsyncSession,
    actor: Principal,
    *,
    username: str,
    password: str,
    role: UserRole,
    display_name: str | None,
    origin: RequestOrigin,
    server_name: str | None = None,
) -> User:
    if not can_manage(actor.role, role):
        raise RoleNotAssignableError
    if role in ADMIN_ROLES:
        require_recent_password(actor.session)
    check_password_policy(password, username=username, role=role, server_name=server_name)
    await db.commit()  # no pooled connection is held while Argon2 runs
    password_hash = await hash_password(password)
    # The administrator knows this password: the owner replaces it at first sign-in.
    user = User(
        id=uuid7(),
        username=username,
        role=role,
        password_hash=password_hash,
        password_change_required=True,
    )
    db.add(user)
    child = role == UserRole.CHILD  # every profile of a CHILD account is a child profile
    db.add(
        Profile(
            id=uuid7(),
            user_id=user.id,
            display_name=display_name or username,
            is_child=child,
            max_age_rating=CHILD_DEFAULT_MAX_AGE_RATING if child else None,
        )
    )
    record_audit_event(
        db,
        "user.created",
        actor_user_id=actor.user_id,
        target_type="user",
        target_id=user.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details={"username": username, "role": role.value},
    )
    _announce_user_change(db, user.id, "created")
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "uq_users_username" in str(exc.orig):
            raise UsernameTakenError from exc
        raise
    return user


def _check_update(
    actor: Principal,
    user: User,
    *,
    new_role: UserRole | None,
    disable: bool | None,
    password: str | None,
    server_name: str | None,
) -> None:
    """Raise if ``actor`` may not apply the change to ``user``."""
    ensure_can_manage(actor, user)
    if new_role is not None and not can_manage(actor.role, new_role):
        raise RoleNotAssignableError
    if user.id == actor.user_id and (password is not None or disable is True):
        raise OwnAccountError
    promotes = new_role in ADMIN_ROLES and new_role != user.role
    administrator = user.role in ADMIN_ROLES or new_role in ADMIN_ROLES
    enables = disable is False and user.is_disabled
    # Taking over an administrator account (a password the actor knows, or
    # re-enabling it) is as powerful as creating one: it needs a recent password.
    if promotes or (administrator and (password is not None or enables)):
        require_recent_password(actor.session)
    if password is not None:
        check_password_policy(
            password, username=user.username, role=new_role or user.role, server_name=server_name
        )


async def update_user(
    db: AsyncSession,
    actor: Principal,
    user_id: uuid.UUID,
    *,
    changes: dict[str, Any],
    origin: RequestOrigin,
    server_name: str | None = None,
) -> User:
    """Apply ``changes`` (keys ``role``, ``disabled``, ``password``) to an account.

    A new password is checked and hashed before the row is locked, without a
    pooled connection held while Argon2 runs; the checks then run again on
    the locked row, in case the account changed in the meantime.
    """
    new_role: UserRole | None = changes.get("role")
    disable: bool | None = changes.get("disabled")
    password: str | None = changes.get("password")

    def check(user: User) -> None:
        _check_update(
            actor,
            user,
            new_role=new_role,
            disable=disable,
            password=password,
            server_name=server_name,
        )

    check(await get_user(db, user_id))
    password_hash: str | None = None
    if password is not None:
        await db.commit()  # no pooled connection is held while Argon2 runs
        password_hash = await hash_password(password)
    user = await get_user(db, user_id, for_update=True)
    check(user)

    loses_superadmin = _is_active_superadmin(user) and (
        (new_role is not None and new_role != UserRole.SUPERADMIN) or disable is True
    )
    if loses_superadmin:
        await _ensure_other_active_superadmin(db, user)

    audit: dict[str, Any] = {}
    revoke_reason: SessionRevocationReason | None = None
    if new_role is not None and new_role != user.role:
        audit["role"] = {"from": user.role.value, "to": new_role.value}
        user.role = new_role
        if new_role == UserRole.CHILD:
            audit["child_profiles"] = await make_child_profiles(db, user.id)
    if disable is True and not user.is_disabled:
        user.disabled_at = _now()
        audit["disabled"] = True
        revoke_reason = SessionRevocationReason.USER_DISABLED
    elif disable is False and user.is_disabled:
        user.disabled_at = None
        audit["disabled"] = False
    if password_hash is not None:
        user.password_hash = password_hash
        user.password_change_required = True
        revoke_reason = revoke_reason or SessionRevocationReason.PASSWORD_CHANGED

    revoked = 0
    if revoke_reason is not None:
        revoked = await revoke_user_sessions(db, user.id, revoke_reason)
    if "role" in audit:
        # The account's sockets re-read their role before delivering this.
        publish_after_commit(
            db, Event(ACCOUNT_UPDATED, {"user_id": user.id}, Audience.for_users(user.id))
        )
    if audit or password_hash is not None:
        _announce_user_change(db, user.id, "updated")
    if audit:
        if audit.get("disabled") is True:
            audit["sessions_revoked"] = revoked
        _audit(db, "user.updated", actor, user, origin, audit)
    if password_hash is not None:
        # A separate action: audit details mask keys that mention passwords.
        _audit(db, "user.password.reset", actor, user, origin, {"sessions_revoked": revoked})
    await db.commit()
    return user


def _audit(
    db: AsyncSession,
    action: str,
    actor: Principal,
    user: User,
    origin: RequestOrigin,
    details: dict[str, Any],
) -> None:
    record_audit_event(
        db,
        action,
        actor_user_id=actor.user_id,
        target_type="user",
        target_id=user.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details=details,
    )


async def delete_user(
    db: AsyncSession, actor: Principal, user_id: uuid.UUID, *, origin: RequestOrigin
) -> list[str]:
    """Delete an account with its profiles and sessions; returns the files of
    its profile pictures for the caller to remove."""
    user = await get_user(db, user_id, for_update=True)
    ensure_can_manage(actor, user)
    if user.id == actor.user_id:
        raise CannotDeleteSelfError
    if _is_active_superadmin(user):
        await _ensure_other_active_superadmin(db, user)
    record_audit_event(
        db,
        "user.deleted",
        actor_user_id=actor.user_id,
        target_type="user",
        target_id=user.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details={"username": user.username, "role": user.role.value},
    )
    # The sessions go with the account (ON DELETE CASCADE); close their sockets.
    publish_after_commit(
        db,
        Event(SESSION_REVOKED, {"reason": "account_deleted"}, Audience.for_users(user.id)),
    )
    _announce_user_change(db, user.id, "deleted")
    avatars = [
        name
        for name in await db.scalars(
            select(Profile.avatar_file).where(
                Profile.user_id == user.id, Profile.avatar_file.is_not(None)
            )
        )
        if name is not None
    ]
    await db.delete(user)
    await db.commit()
    return avatars


# Temporary passwords from the recovery command: 24 URL-safe characters.
TEMPORARY_PASSWORD_BYTES = 18


async def recover_account(
    db: AsyncSession, username: str, *, enable: bool = False
) -> tuple[User, str]:
    """Give an account a temporary password from the host (``framehall users reset-password``).

    For when nobody who could reset it can sign in (AUTH_REQUIREMENTS PW-8).
    The owner must change the password at the next sign-in; every session of
    the account is signed out. With ``enable`` a disabled account is enabled.
    Returns the account and the temporary password, which is shown once.
    """
    user = await db.scalar(
        select(User).where(User.username == normalize_username(username)).with_for_update()
    )
    if user is None:
        raise UserNotFoundError
    temporary = secrets.token_urlsafe(TEMPORARY_PASSWORD_BYTES)
    user.password_hash = await hash_password(temporary)
    user.password_change_required = True
    details: dict[str, Any] = {"via": "command_line"}
    if enable and user.is_disabled:
        user.disabled_at = None
        details["enabled"] = True
    details["sessions_revoked"] = await revoke_user_sessions(
        db, user.id, SessionRevocationReason.PASSWORD_CHANGED
    )
    record_audit_event(
        db,
        "user.password.reset",
        actor_user_id=None,
        target_type="user",
        target_id=user.id,
        details=details,
    )
    await db.commit()
    return user, temporary
