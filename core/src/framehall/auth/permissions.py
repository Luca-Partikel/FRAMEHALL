"""Roles and permissions (ADR-0006).

Permissions are a fixed set mapped from roles and checked by FastAPI
dependencies on every endpoint that needs more than a signed-in user. Which
accounts an administrator may change is a second rule (``can_manage``):
ADMINs manage USER and CHILD accounts, SUPERADMINs manage every account.

No permission applies while the session's active profile is a child
profile (AUTH_REQUIREMENTS AZ-4): a child at a shared device can switch
profiles, but not administer accounts or lift restrictions.
"""

from __future__ import annotations

import enum
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import AppError
from framehall.auth.dependencies import CurrentPrincipal, Principal
from framehall.db.session import get_session
from framehall.profiles.restrictions import active_profile
from framehall.users.models import UserRole


class Permission(enum.StrEnum):
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    SESSIONS_MANAGE = "sessions.manage"
    # Read and change the server settings, read diagnostics (WP-B7).
    SETTINGS_MANAGE = "settings.manage"
    # Read the audit log (SUPERADMIN only: it holds every account's sign-ins).
    AUDIT_READ = "audit.read"
    # See background jobs and cancel the ones whose type allows it.
    JOBS_MANAGE = "jobs.manage"
    # Create, rename and delete the profiles of one's own account, set their PINs.
    PROFILES_MANAGE = "profiles.manage"
    # Set content restrictions (``is_child``, ``max_age_rating``) and manage the
    # profiles of other accounts (AUTH_REQUIREMENTS AZ-4).
    PROFILES_RESTRICT = "profiles.restrict"
    # Create, change, scan and delete libraries; edit item metadata.
    LIBRARIES_MANAGE = "libraries.manage"
    # Look up items and manage downloads in the Source Manager.
    SOURCES_MANAGE = "sources.manage"
    # Change Source Manager providers and confirm private copies (SUPERADMIN only).
    SOURCES_CONFIGURE = "sources.configure"


ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.SUPERADMIN: frozenset(Permission),
    UserRole.ADMIN: frozenset(
        {
            Permission.USERS_READ,
            Permission.USERS_MANAGE,
            Permission.SESSIONS_MANAGE,
            Permission.SETTINGS_MANAGE,
            Permission.JOBS_MANAGE,
            Permission.PROFILES_MANAGE,
            Permission.PROFILES_RESTRICT,
            Permission.LIBRARIES_MANAGE,
            Permission.SOURCES_MANAGE,
        }
    ),
    UserRole.USER: frozenset({Permission.PROFILES_MANAGE}),
    UserRole.CHILD: frozenset(),
}

_MANAGEABLE_ROLES: dict[UserRole, frozenset[UserRole]] = {
    UserRole.SUPERADMIN: frozenset(UserRole),
    UserRole.ADMIN: frozenset({UserRole.USER, UserRole.CHILD}),
    UserRole.USER: frozenset(),
    UserRole.CHILD: frozenset(),
}


class PermissionDeniedError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "permission_denied", "Your role does not allow this.")


class ChildProfileActiveError(AppError):
    def __init__(self) -> None:
        super().__init__(
            403,
            "child_profile_active",
            "Not available while a child profile is active. Switch profiles first.",
        )


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_manage(actor_role: UserRole, target_role: UserRole) -> bool:
    """Whether an account with ``actor_role`` may change accounts with ``target_role``."""
    return target_role in _MANAGEABLE_ROLES[actor_role]


async def ensure_no_child_profile(db: AsyncSession, principal: Principal) -> None:
    """Raise while the session's active profile is a child profile."""
    current = await active_profile(db, principal)
    if current is not None and current.is_child:
        raise ChildProfileActiveError


def require(
    permission: Permission,
) -> Callable[[Principal, AsyncSession], Awaitable[Principal]]:
    """Dependency factory: the signed-in caller must hold ``permission``."""

    async def dependency(
        principal: CurrentPrincipal, db: Annotated[AsyncSession, Depends(get_session)]
    ) -> Principal:
        if not has_permission(principal.role, permission):
            raise PermissionDeniedError
        await ensure_no_child_profile(db, principal)
        return principal

    return dependency


UsersReader = Annotated[Principal, Depends(require(Permission.USERS_READ))]
UsersManager = Annotated[Principal, Depends(require(Permission.USERS_MANAGE))]
SessionsManager = Annotated[Principal, Depends(require(Permission.SESSIONS_MANAGE))]
SettingsManager = Annotated[Principal, Depends(require(Permission.SETTINGS_MANAGE))]
AuditReader = Annotated[Principal, Depends(require(Permission.AUDIT_READ))]
JobsManager = Annotated[Principal, Depends(require(Permission.JOBS_MANAGE))]
ProfilesManager = Annotated[Principal, Depends(require(Permission.PROFILES_MANAGE))]
ProfilesRestrictor = Annotated[Principal, Depends(require(Permission.PROFILES_RESTRICT))]
LibrariesManager = Annotated[Principal, Depends(require(Permission.LIBRARIES_MANAGE))]
SourcesManager = Annotated[Principal, Depends(require(Permission.SOURCES_MANAGE))]
SourcesConfigurator = Annotated[Principal, Depends(require(Permission.SOURCES_CONFIGURE))]
