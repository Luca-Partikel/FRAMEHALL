"""Roles and permissions (ADR-0006).

Permissions are a fixed set mapped from roles and checked by FastAPI
dependencies on every endpoint that needs more than a signed-in user. Which
accounts an administrator may change is a second rule (``can_manage``):
ADMINs manage USER and CHILD accounts, SUPERADMINs manage every account.
"""

from __future__ import annotations

import enum
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends

from framehall.api.errors import AppError
from framehall.auth.dependencies import CurrentPrincipal, Principal
from framehall.users.models import UserRole


class Permission(enum.StrEnum):
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    SESSIONS_MANAGE = "sessions.manage"


ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.SUPERADMIN: frozenset(Permission),
    UserRole.ADMIN: frozenset(
        {Permission.USERS_READ, Permission.USERS_MANAGE, Permission.SESSIONS_MANAGE}
    ),
    UserRole.USER: frozenset(),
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


def has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def can_manage(actor_role: UserRole, target_role: UserRole) -> bool:
    """Whether an account with ``actor_role`` may change accounts with ``target_role``."""
    return target_role in _MANAGEABLE_ROLES[actor_role]


def require(permission: Permission) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: the signed-in caller must hold ``permission``."""

    async def dependency(principal: CurrentPrincipal) -> Principal:
        if not has_permission(principal.role, permission):
            raise PermissionDeniedError
        return principal

    return dependency


UsersReader = Annotated[Principal, Depends(require(Permission.USERS_READ))]
UsersManager = Annotated[Principal, Depends(require(Permission.USERS_MANAGE))]
SessionsManager = Annotated[Principal, Depends(require(Permission.SESSIONS_MANAGE))]
