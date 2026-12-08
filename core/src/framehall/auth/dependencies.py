"""FastAPI dependencies: who is calling, and over which transport.

Native apps send ``Authorization: Bearer <access token>``. Browser clients
(Studio) use the ``framehall_access`` cookie and must send the CSRF token in
the ``X-CSRF-Token`` header on every state-changing request.
"""

from __future__ import annotations

import ipaddress
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.middleware import request_id_from_scope
from framehall.auth.models import AuthSession
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.service import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    IssuedTokens,
    NotAuthenticatedError,
    authenticate,
    check_csrf,
)
from framehall.config import Settings
from framehall.db.base import IPAddress
from framehall.db.session import get_session
from framehall.users.models import User, UserRole

ACCESS_COOKIE = "framehall_access"
REFRESH_COOKIE = "framehall_refresh"
CSRF_COOKIE = "framehall_csrf"
CSRF_HEADER = "X-CSRF-Token"
# The refresh cookie is only sent to the endpoints that use it.
REFRESH_COOKIE_PATH = "/api/v1/auth"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_bearer = HTTPBearer(auto_error=False, description="Access token from login or refresh.")


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller of a request."""

    user: User
    session: AuthSession
    via_cookie: bool

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def role(self) -> UserRole:
        return self.user.role


def client_ip(request: Request) -> IPAddress | None:
    """Client address; Uvicorn already applied trusted proxy headers."""
    if request.client is None:
        return None
    try:
        return ipaddress.ip_address(request.client.host)
    except ValueError:
        return None


def request_id(request: Request) -> str | None:
    return request_id_from_scope(request.scope)


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_principal(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Require a valid access token (bearer header first, then cookie)."""
    if credentials is not None:
        token, via_cookie = credentials.credentials, False
    else:
        cookie = request.cookies.get(ACCESS_COOKIE)
        if not cookie:
            raise NotAuthenticatedError
        token, via_cookie = cookie, True
    auth_session, user = await authenticate(db, token, client_ip(request))
    if via_cookie and request.method not in SAFE_METHODS:
        check_csrf(auth_session, request.headers.get(CSRF_HEADER))
    return Principal(user=user, session=auth_session, via_cookie=via_cookie)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def _secure(request: Request, settings: Settings) -> bool:
    if settings.cookie_secure == "always":
        return True
    if settings.cookie_secure == "never":
        return False
    return request.url.scheme == "https"


def set_auth_cookies(
    response: Response, request: Request, settings: Settings, issued: IssuedTokens
) -> None:
    secure = _secure(request, settings)
    response.set_cookie(
        ACCESS_COOKIE,
        issued.access_token,
        max_age=int(ACCESS_TOKEN_TTL.total_seconds()),
        path="/",
        secure=secure,
        httponly=True,
        samesite="strict",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=int(REFRESH_TOKEN_TTL.total_seconds()),
        path=REFRESH_COOKIE_PATH,
        secure=secure,
        httponly=True,
        samesite="strict",
    )
    if issued.csrf_token is not None:
        # Readable by the page's JavaScript, which copies it into the CSRF header.
        response.set_cookie(
            CSRF_COOKIE,
            issued.csrf_token,
            max_age=int(REFRESH_TOKEN_TTL.total_seconds()),
            path="/",
            secure=secure,
            httponly=False,
            samesite="strict",
        )


def clear_auth_cookies(response: Response, request: Request, settings: Settings) -> None:
    secure = _secure(request, settings)
    for name, path, httponly in (
        (ACCESS_COOKIE, "/", True),
        (REFRESH_COOKIE, REFRESH_COOKIE_PATH, True),
        (CSRF_COOKIE, "/", False),
    ):
        response.delete_cookie(name, path=path, secure=secure, httponly=httponly, samesite="strict")
