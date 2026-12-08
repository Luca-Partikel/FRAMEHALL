"""Endpoints for first-run setup (``/api/v1/setup``) and authentication (``/api/v1/auth``)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.api.pagination import (
    DEFAULT_LIMIT,
    CursorParam,
    LimitParam,
    Page,
    decode_cursor,
    encode_cursor,
)
from framehall.auth import service
from framehall.auth.dependencies import (
    CSRF_HEADER,
    REFRESH_COOKIE,
    CurrentPrincipal,
    PrincipalAllowingPasswordChange,
    check_same_origin,
    clear_auth_cookies,
    client_ip,
    ensure_cookie_transport,
    get_rate_limiter,
    get_settings,
    request_id,
    set_auth_cookies,
)
from framehall.auth.models import SessionRevocationReason
from framehall.auth.rate_limit import RateLimiter
from framehall.auth.schemas import (
    ClientDescription,
    LoginRequest,
    MeResponse,
    PasswordChangeRequest,
    ReauthenticateRequest,
    RefreshRequest,
    SessionInfo,
    SetupRequest,
    SetupStatus,
    TokenResponse,
    UserSummary,
)
from framehall.auth.setup import setup_required
from framehall.config import Settings
from framehall.db.session import get_session
from framehall.server import settings as server_settings

DbSession = Annotated[AsyncSession, Depends(get_session)]
Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


setup_router = APIRouter(prefix="/setup", tags=["setup"])
auth_router = APIRouter(prefix="/auth", tags=["auth"])


def _origin(request: Request) -> service.RequestOrigin:
    return service.RequestOrigin(ip_address=client_ip(request), request_id=request_id(request))


def _client(request: Request, body: ClientDescription) -> service.ClientInfo:
    return service.ClientInfo(
        device_name=body.device_name,
        platform=body.platform,
        client_version=body.client_version,
        origin=_origin(request),
    )


def _token_response(
    issued: service.IssuedTokens,
    *,
    request: Request,
    response: Response,
    settings: Settings,
    use_cookies: bool,
) -> TokenResponse:
    if use_cookies:
        set_auth_cookies(response, request, settings, issued)
    return TokenResponse(
        access_token=None if use_cookies else issued.access_token,
        access_expires_at=issued.session.access_expires_at,
        refresh_token=None if use_cookies else issued.refresh_token,
        refresh_expires_at=issued.session.refresh_expires_at,
        csrf_token=issued.csrf_token if use_cookies else None,
        user=UserSummary.of(issued.user),
        session=SessionInfo.of(issued.session, current_id=issued.session.id),
    )


# --- setup ---------------------------------------------------------------------------------


@setup_router.get("", summary="Is first-run setup still required?")
async def get_setup_status(db: DbSession) -> SetupStatus:
    return SetupStatus(setup_required=await setup_required(db))


@setup_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create the first SUPERADMIN with the setup token",
    responses=_problems(403, 409, 422, 429, 503),
)
async def post_setup(
    body: SetupRequest,
    request: Request,
    response: Response,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
) -> TokenResponse:
    if body.use_cookies:
        ensure_cookie_transport(request, settings)
        check_same_origin(request)
    issued = await service.complete_setup(
        db,
        settings,
        limiter,
        setup_token=body.setup_token,
        username=body.username,
        password=body.password,
        display_name=body.display_name,
        client=_client(request, body),
        use_cookies=body.use_cookies,
    )
    return _token_response(
        issued, request=request, response=response, settings=settings, use_cookies=body.use_cookies
    )


# --- authentication ------------------------------------------------------------------------


@auth_router.post(
    "/login", summary="Sign in and start a session", responses=_problems(401, 403, 422, 429, 503)
)
async def post_login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
) -> TokenResponse:
    if body.use_cookies:
        ensure_cookie_transport(request, settings)
        check_same_origin(request)
    issued = await service.login(
        db,
        limiter,
        username=body.username,
        password=body.password,
        client=_client(request, body),
        use_cookies=body.use_cookies,
        max_age=settings.session_max_age(body.platform.value, cookies=body.use_cookies),
    )
    return _token_response(
        issued, request=request, response=response, settings=settings, use_cookies=body.use_cookies
    )


@auth_router.post(
    "/refresh",
    summary="Exchange the refresh token for new tokens",
    description=(
        "The refresh token is rotated: the old one stops working. Presenting an already "
        "rotated token again signs the whole session out (`refresh_token_reused`), except "
        "within a few seconds of the rotation, which answers 409 `refresh_token_rotated`. "
        "Browser clients omit the body token, send the cookie and the CSRF header."
    ),
    responses=_problems(401, 403, 409, 422, 429, 503),
)
async def post_refresh(
    request: Request,
    response: Response,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
    body: RefreshRequest | None = None,
) -> TokenResponse:
    body_token = body.refresh_token if body is not None else None
    from_cookie = body_token is None
    token = request.cookies.get(REFRESH_COOKIE) if from_cookie else body_token
    if not token:
        raise service.InvalidRefreshTokenError
    if from_cookie:
        ensure_cookie_transport(request, settings)
        check_same_origin(request)
    issued = await service.refresh(
        db,
        limiter,
        refresh_token=token,
        origin=_origin(request),
        csrf_token=request.headers.get(CSRF_HEADER),
        require_csrf=from_cookie,
    )
    return _token_response(
        issued, request=request, response=response, settings=settings, use_cookies=from_cookie
    )


@auth_router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="End the current session",
    responses=_problems(401, 403),
)
async def post_logout(
    principal: PrincipalAllowingPasswordChange,
    request: Request,
    response: Response,
    db: DbSession,
    settings: AppSettings,
) -> None:
    await service.revoke_session(
        db,
        principal.session,
        SessionRevocationReason.LOGOUT,
        actor_user_id=principal.user_id,
        client_ip=client_ip(request),
        request_id=request_id(request),
    )
    clear_auth_cookies(response, request, settings)


@auth_router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change the current user's password",
    description="Every other session of the user is signed out; this one stays.",
    responses=_problems(401, 403, 422, 429, 503),
)
async def post_password(
    body: PasswordChangeRequest,
    principal: PrincipalAllowingPasswordChange,
    request: Request,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
) -> None:
    await service.change_own_password(
        db,
        limiter,
        user=principal.user,
        current_session=principal.session,
        current_password=body.current_password,
        new_password=body.new_password,
        origin=_origin(request),
        server_name=await server_settings.server_name(db, settings),
    )


@auth_router.post(
    "/reauthenticate",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Confirm the password for sensitive operations",
    description=(
        "Sensitive operations (creating or promoting administrators) need the password "
        "entered in the same session within the last 10 minutes; otherwise they answer "
        "403 reauthentication_required."
    ),
    responses=_problems(401, 403, 422, 429, 503),
)
async def post_reauthenticate(
    body: ReauthenticateRequest,
    principal: CurrentPrincipal,
    request: Request,
    db: DbSession,
    limiter: Limiter,
) -> None:
    await service.reauthenticate(
        db,
        limiter,
        user=principal.user,
        auth_session=principal.session,
        password=body.password,
        origin=_origin(request),
    )


@auth_router.get("/me", summary="The current user and session", responses=_problems(401))
async def get_me(principal: PrincipalAllowingPasswordChange) -> MeResponse:
    return MeResponse(
        user=UserSummary.of(principal.user),
        session=SessionInfo.of(principal.session, current_id=principal.session.id),
    )


@auth_router.get(
    "/sessions",
    summary="The current user's active sessions",
    responses=_problems(400, 401, 422),
)
async def list_sessions(
    principal: CurrentPrincipal,
    db: DbSession,
    limit: LimitParam = DEFAULT_LIMIT,
    cursor: CursorParam = None,
) -> Page[SessionInfo]:
    rows = await service.list_active_sessions(
        db, principal.user_id, limit=limit, after=decode_cursor(cursor)
    )
    page, more = rows[:limit], len(rows) > limit
    return Page[SessionInfo](
        items=[SessionInfo.of(row, current_id=principal.session.id) for row in page],
        next_cursor=encode_cursor(page[-1].id) if more else None,
    )


@auth_router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out one of the current user's sessions",
    responses=_problems(401, 403, 404),
)
async def delete_session(
    session_id: uuid.UUID,
    principal: CurrentPrincipal,
    request: Request,
    response: Response,
    db: DbSession,
    settings: AppSettings,
) -> None:
    auth_session = await service.get_active_session(db, principal.user_id, session_id)
    await service.revoke_session(
        db,
        auth_session,
        SessionRevocationReason.REVOKED_BY_USER,
        actor_user_id=principal.user_id,
        client_ip=client_ip(request),
        request_id=request_id(request),
    )
    if auth_session.id == principal.session.id and principal.via_cookie:
        clear_auth_cookies(response, request, settings)


router = APIRouter()
router.include_router(setup_router)
router.include_router(auth_router)
