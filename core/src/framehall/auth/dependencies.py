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
from urllib.parse import urlsplit

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from framehall.api.errors import AppError
from framehall.api.middleware import request_id_from_scope
from framehall.auth.models import AuthSession
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.service import (
    ACCESS_TOKEN_TTL,
    REFRESH_TOKEN_TTL,
    CsrfError,
    IssuedTokens,
    NotAuthenticatedError,
    PasswordChangeRequiredError,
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


def client_ip(request: HTTPConnection) -> IPAddress | None:
    """Client address (of a request or a WebSocket); Uvicorn applied trusted proxy headers."""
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


async def get_principal_allowing_password_change(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Require a valid access token (bearer header first, then cookie).

    Accounts that must change their password get through here; only the
    endpoints that let them do that (and read themselves, sign out) use it.
    """
    if credentials is not None:
        token, via_cookie = credentials.credentials, False
    else:
        cookie = request.cookies.get(ACCESS_COOKIE)
        if not cookie:
            raise NotAuthenticatedError
        token, via_cookie = cookie, True
    auth_session, user = await authenticate(db, token, client_ip(request))
    if via_cookie and request.method not in SAFE_METHODS:
        check_same_origin(request)
        check_csrf(auth_session, request.headers.get(CSRF_HEADER))
    return Principal(user=user, session=auth_session, via_cookie=via_cookie)


PrincipalAllowingPasswordChange = Annotated[
    Principal, Depends(get_principal_allowing_password_change)
]


async def get_principal(principal: PrincipalAllowingPasswordChange) -> Principal:
    """The signed-in caller, refused while their password must be changed (403)."""
    if principal.user.password_change_required:
        raise PasswordChangeRequiredError
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


class HttpsRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            400,
            "https_required",
            "Browser sign-in needs HTTPS on this server. Open it with https:// "
            "or ask the administrator.",
        )


def _is_loopback(request: Request) -> bool:
    address = client_ip(request)
    return address is not None and address.is_loopback


def ensure_cookie_transport(request: Request, settings: Settings) -> None:
    """Refuse cookie sessions over plain HTTP unless the administrator opted in.

    With ``Secure`` cookies a browser silently drops them on ``http://``; a
    clear error is better. Loopback clients are exempt: browsers accept
    ``Secure`` cookies from ``http://localhost``.
    """
    if (
        settings.effective_cookie_secure == "always"
        and request.url.scheme != "https"
        and not _is_loopback(request)
    ):
        raise HttpsRequiredError


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin_tuple(scheme: str, netloc: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(f"{scheme}://{netloc}")
        port = parts.port or _DEFAULT_PORTS.get(scheme)
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return scheme, parts.hostname.lower(), port


_CROSS_SITE = "The request came from another site."


# WebSocket handshakes carry ws:// or wss:// URLs; browsers send the page's http(s) origin.
_WEB_SCHEMES = {"ws": "http", "wss": "https"}


def is_same_origin(connection: HTTPConnection) -> bool:
    """False for browser requests from another site; requests without ``Origin`` pass."""
    if connection.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = connection.headers.get("origin")
    if origin is None:
        return True
    parsed = urlsplit(origin)
    scheme = _WEB_SCHEMES.get(connection.url.scheme, connection.url.scheme)
    own = _origin_tuple(scheme, connection.headers.get("host", ""))
    theirs = _origin_tuple(parsed.scheme, parsed.netloc) if parsed.scheme else None
    return own is not None and theirs is not None and own == theirs


def check_same_origin(request: Request) -> None:
    """Reject cross-site browser requests (defence in depth next to SameSite and CSRF)."""
    if not is_same_origin(request):
        raise CsrfError(_CROSS_SITE)


def _secure(request: Request, settings: Settings) -> bool:
    mode = settings.effective_cookie_secure
    if mode == "always":
        return True
    if mode == "never":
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
