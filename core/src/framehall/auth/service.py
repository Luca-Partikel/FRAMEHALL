"""Authentication flows: first-run setup, login, refresh, logout and sessions (ADR-0006).

Functions here take an ``AsyncSession`` and commit their own changes, so an
action and its audit record land in one transaction. Errors are ``AppError``
subclasses with stable problem codes; messages never say whether a username
exists.
"""

from __future__ import annotations

import hmac
import ipaddress
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from framehall.api.errors import AppError
from framehall.auth.models import (
    AuthSession,
    ClientPlatform,
    RotatedRefreshToken,
    SessionRevocationReason,
)
from framehall.auth.passwords import (
    WeakPasswordError,
    check_password_policy,
    hash_password,
    same_password,
    verify_password,
)
from framehall.auth.rate_limit import (
    LOGIN_FAILURES_PER_ACCOUNT,
    LOGIN_PER_CLIENT,
    PASSWORD_CONFIRM_FAILURES,
    REFRESH_PER_CLIENT,
    SETUP_PER_CLIENT,
    RateLimiter,
)
from framehall.auth.setup import read_setup_token, remove_setup_token, setup_required
from framehall.auth.tokens import (
    ACCESS_TOKEN_PREFIX,
    CSRF_TOKEN_PREFIX,
    REFRESH_TOKEN_PREFIX,
    hash_token,
    new_token,
    tokens_equal,
)
from framehall.config import Settings
from framehall.db.base import IPAddress
from framehall.db.ids import uuid7
from framehall.events import Audience, Event, publish_after_commit
from framehall.events.types import SESSION_REVOKED
from framehall.playback.ending import end_for_auth_sessions
from framehall.profiles.hooks import unlock_profiles
from framehall.profiles.models import Profile
from framehall.server.audit import record_audit_event
from framehall.users.models import User, UserRole, normalize_username

log = structlog.get_logger(__name__)

ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=30)
# A rotated refresh token presented again within this window is treated as a
# race between two requests of the same client (two tabs, app resume), not as
# theft: the request fails with 409 and the session stays valid.
REFRESH_REUSE_GRACE = timedelta(seconds=10)
# last_seen_at is written at most this often per session.
LAST_SEEN_INTERVAL = timedelta(minutes=5)
# Sensitive operations need the password entered in the same session this
# recently (AUTH_REQUIREMENTS SE-7).
REAUTHENTICATION_WINDOW = timedelta(minutes=10)
# pg_advisory_xact_lock key serialising first-run setup.
SETUP_LOCK_KEY = 0x46484E53  # "FHNS"


# --- errors --------------------------------------------------------------------------------

_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


class NotAuthenticatedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            401, "not_authenticated", "Authentication is required.", headers=_BEARER_CHALLENGE
        )


class InvalidTokenError(AppError):
    def __init__(self) -> None:
        super().__init__(
            401,
            "invalid_token",
            "The access token is not valid.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )


class TokenExpiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            401,
            "token_expired",
            "The access token has expired; refresh it.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )


class InvalidCredentialsError(AppError):
    def __init__(self) -> None:
        super().__init__(401, "invalid_credentials", "Username or password is incorrect.")


class AccountDisabledError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "account_disabled", "This account is disabled.")


class InvalidRefreshTokenError(AppError):
    def __init__(self) -> None:
        super().__init__(401, "invalid_refresh_token", "The refresh token is not valid.")


class RefreshTokenReusedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            401,
            "refresh_token_reused",
            "The refresh token was already used. The session has been signed out.",
        )


class RefreshTokenRotatedError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "refresh_token_rotated",
            "The refresh token was just exchanged by another request; use the newest token.",
        )


class CsrfError(AppError):
    def __init__(self, detail: str = "The CSRF token is missing or does not match.") -> None:
        super().__init__(403, "csrf_failed", detail)


class SetupCompletedError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "setup_completed", "This server is already set up.")


class InvalidSetupTokenError(AppError):
    def __init__(self) -> None:
        super().__init__(
            403,
            "invalid_setup_token",
            "The setup token is not valid. It is in the setup-token file of the "
            "configuration directory; `framehall setup-token` issues a new one.",
        )


class InvalidCurrentPasswordError(AppError):
    def __init__(self) -> None:
        super().__init__(403, "invalid_current_password", "The current password is incorrect.")


class ReauthenticationRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            403,
            "reauthentication_required",
            "Confirm your password first (POST /api/v1/auth/reauthenticate), then try again.",
        )


class PasswordChangeRequiredError(AppError):
    def __init__(self) -> None:
        super().__init__(
            403,
            "password_change_required",
            "Your password was set by someone else. Choose your own with "
            "POST /api/v1/auth/password first.",
        )


class SessionNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "session_not_found", "No such session.")


# --- data ----------------------------------------------------------------------------------


# IPv6 clients are rate-limited by network: one home connection or server
# gets a whole /64, so per-address limits would give an attacker a fresh
# budget for every address.
IPV6_RATE_LIMIT_PREFIX = 64


@dataclass(frozen=True, slots=True)
class RequestOrigin:
    """Where a request came from, as observed by the server."""

    ip_address: IPAddress | None
    request_id: str | None = None

    @property
    def rate_limit_subject(self) -> str:
        """Key for per-client limits: the IPv4 address or the IPv6 /64 network.

        Audit events and the session list keep the full address.
        """
        address = self.ip_address
        if address is None:
            return "unknown"
        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped is not None:
                return str(address.ipv4_mapped)
            network = ipaddress.IPv6Network((address, IPV6_RATE_LIMIT_PREFIX), strict=False)
            return str(network)
        return str(address)


@dataclass(frozen=True, slots=True)
class ClientInfo:
    """What a signing-in client says about itself, plus the request origin."""

    device_name: str
    platform: ClientPlatform
    client_version: str | None
    origin: RequestOrigin


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    """A session with freshly issued tokens. The plain tokens exist only here."""

    session: AuthSession
    user: User
    access_token: str
    refresh_token: str
    csrf_token: str | None


def _now() -> datetime:
    return datetime.now(UTC)


def _new_tokens(auth_session: AuthSession, *, with_csrf: bool) -> tuple[str, str, str | None]:
    """Generate tokens, store their hashes on ``auth_session`` and return the plain values.

    Token lifetimes end at the latest with the session (``expires_at``).
    """
    now = _now()
    access_token = new_token(ACCESS_TOKEN_PREFIX)
    refresh_token = new_token(REFRESH_TOKEN_PREFIX)
    csrf_token = new_token(CSRF_TOKEN_PREFIX) if with_csrf else None
    auth_session.access_token_hash = hash_token(access_token)
    auth_session.access_expires_at = min(now + ACCESS_TOKEN_TTL, auth_session.expires_at)
    auth_session.refresh_token_hash = hash_token(refresh_token)
    auth_session.refresh_expires_at = min(now + REFRESH_TOKEN_TTL, auth_session.expires_at)
    auth_session.csrf_token_hash = hash_token(csrf_token) if csrf_token else None
    return access_token, refresh_token, csrf_token


def _start_session(
    db: AsyncSession, user: User, client: ClientInfo, *, use_cookies: bool, max_age: timedelta
) -> IssuedTokens:
    """A new session after the password was entered; it ends after ``max_age`` at the latest."""
    now = _now()
    auth_session = AuthSession(
        id=uuid7(),
        user_id=user.id,
        device_name=client.device_name,
        platform=client.platform,
        client_version=client.client_version,
        ip_address=client.origin.ip_address,
        expires_at=now + max_age,
        password_verified_at=now,
    )
    access_token, refresh_token, csrf_token = _new_tokens(auth_session, with_csrf=use_cookies)
    db.add(auth_session)
    return IssuedTokens(auth_session, user, access_token, refresh_token, csrf_token)


def _revoke(db: AsyncSession, auth_session: AuthSession, reason: SessionRevocationReason) -> None:
    auth_session.revoked_at = _now()
    auth_session.revoked_reason = reason
    announce_sessions_ended(db, [auth_session.id], reason)


def announce_sessions_ended(
    db: AsyncSession, session_ids: Sequence[uuid.UUID], reason: str
) -> None:
    """Tell the sockets of these sessions, once ``db`` commits, and close them (AUTHZ-05)."""
    if session_ids:
        publish_after_commit(
            db,
            Event(SESSION_REVOKED, {"reason": reason}, Audience.for_sessions(*session_ids)),
        )


# --- setup ---------------------------------------------------------------------------------


async def complete_setup(
    db: AsyncSession,
    settings: Settings,
    limiter: RateLimiter,
    *,
    setup_token: str,
    username: str,
    password: str,
    display_name: str | None,
    client: ClientInfo,
    use_cookies: bool,
) -> IssuedTokens:
    """Create the first SUPERADMIN with its first profile and sign it in."""
    await limiter.hit(SETUP_PER_CLIENT, client.origin.rate_limit_subject)
    # Serialise concurrent attempts: exactly one can create the first SUPERADMIN.
    await db.execute(select(func.pg_advisory_xact_lock(SETUP_LOCK_KEY)))
    if not await setup_required(db):
        raise SetupCompletedError
    expected = read_setup_token(settings)
    if expected is None or not tokens_equal(expected, setup_token):
        log.warning("setup_token_rejected", ip_address=str(client.origin.ip_address))
        raise InvalidSetupTokenError

    name = normalize_username(username)
    check_password_policy(
        password, username=name, role=UserRole.SUPERADMIN, server_name=settings.server_name
    )
    user = User(
        id=uuid7(),
        username=name,
        role=UserRole.SUPERADMIN,
        password_hash=await hash_password(password),
        last_login_at=_now(),
    )
    db.add(user)
    db.add(Profile(id=uuid7(), user_id=user.id, display_name=display_name or name))
    issued = _start_session(
        db,
        user,
        client,
        use_cookies=use_cookies,
        max_age=settings.session_max_age(client.platform.value, cookies=use_cookies),
    )
    record_audit_event(
        db,
        "setup.completed",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip_address=client.origin.ip_address,
        request_id=client.origin.request_id,
        details={"username": name},
    )
    await db.commit()
    remove_setup_token(settings)
    log.info("setup_completed", user_id=str(user.id))
    return issued


# --- login and refresh ---------------------------------------------------------------------


async def login(
    db: AsyncSession,
    limiter: RateLimiter,
    *,
    username: str,
    password: str,
    client: ClientInfo,
    use_cookies: bool,
    max_age: timedelta,
) -> IssuedTokens:
    """Sign in with username and password; the session ends after ``max_age`` at the latest."""
    await limiter.hit(LOGIN_PER_CLIENT, client.origin.rate_limit_subject)
    name = normalize_username(username)
    # Failures count per account *and* client address: an attacker elsewhere
    # cannot lock the owner out by sending wrong passwords.
    account_subject = f"{name}|{client.origin.rate_limit_subject}"
    await limiter.check(LOGIN_FAILURES_PER_ACCOUNT, account_subject)

    user = await db.scalar(select(User).where(User.username == name))
    # End the read transaction before hashing: Argon2 takes tens of
    # milliseconds, and a burst of logins must not hold every pooled
    # connection while it waits (``expire_on_commit=False`` keeps ``user``).
    await db.commit()
    verification = await verify_password(user.password_hash if user else None, password)
    if user is None or not verification.valid:
        record_audit_event(
            db,
            "auth.login.failed",
            actor_user_id=user.id if user else None,
            ip_address=client.origin.ip_address,
            request_id=client.origin.request_id,
            details={"username": name, "reason": "invalid_credentials"},
        )
        await db.commit()
        await limiter.hit(LOGIN_FAILURES_PER_ACCOUNT, account_subject)
        raise InvalidCredentialsError
    if user.is_disabled:
        record_audit_event(
            db,
            "auth.login.failed",
            actor_user_id=user.id,
            ip_address=client.origin.ip_address,
            request_id=client.origin.request_id,
            details={"username": name, "reason": "account_disabled"},
        )
        await db.commit()
        raise AccountDisabledError

    await limiter.reset(LOGIN_FAILURES_PER_ACCOUNT, account_subject)
    if verification.needs_rehash:
        user.password_hash = await hash_password(password)
    user.last_login_at = _now()
    await unlock_profiles(
        db,
        limiter,
        user.id,
        ip_address=client.origin.ip_address,
        request_id=client.origin.request_id,
    )
    issued = _start_session(db, user, client, use_cookies=use_cookies, max_age=max_age)
    record_audit_event(
        db,
        "auth.login.succeeded",
        actor_user_id=user.id,
        target_type="auth_session",
        target_id=issued.session.id,
        ip_address=client.origin.ip_address,
        request_id=client.origin.request_id,
        details={"platform": client.platform.value, "device_name": client.device_name},
    )
    await db.commit()
    return issued


async def refresh(
    db: AsyncSession,
    limiter: RateLimiter,
    *,
    refresh_token: str,
    origin: RequestOrigin,
    csrf_token: str | None = None,
    require_csrf: bool = False,
) -> IssuedTokens:
    """Exchange a refresh token for new tokens (rotation with reuse detection)."""
    await limiter.hit(REFRESH_PER_CLIENT, origin.rate_limit_subject)
    token_hash = hash_token(refresh_token)
    row = (
        await db.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.refresh_token_hash == token_hash)
            .with_for_update(of=AuthSession)
        )
    ).first()
    if row is None:
        await _handle_unknown_refresh_token(db, token_hash, origin)
        raise InvalidRefreshTokenError

    auth_session, user = row
    now = _now()
    if auth_session.is_revoked or auth_session.refresh_expires_at <= now or user.is_disabled:
        raise InvalidRefreshTokenError
    if require_csrf:
        check_csrf(auth_session, csrf_token)

    db.add(RotatedRefreshToken(session_id=auth_session.id, token_hash=token_hash))
    await db.execute(
        delete(RotatedRefreshToken).where(
            RotatedRefreshToken.session_id == auth_session.id,
            RotatedRefreshToken.created_at < now - REFRESH_TOKEN_TTL,
        )
    )
    access_token, new_refresh_token, csrf = _new_tokens(
        auth_session, with_csrf=auth_session.csrf_token_hash is not None
    )
    auth_session.last_seen_at = now
    auth_session.ip_address = origin.ip_address
    await db.commit()
    return IssuedTokens(auth_session, user, access_token, new_refresh_token, csrf)


async def _handle_unknown_refresh_token(
    db: AsyncSession, token_hash: bytes, origin: RequestOrigin
) -> None:
    """A refresh token that is not current: detect reuse of a rotated one."""
    rotated = await db.scalar(
        select(RotatedRefreshToken).where(RotatedRefreshToken.token_hash == token_hash)
    )
    if rotated is None:
        return
    # A race between two requests of the same client only while the token
    # that replaced this one has not been exchanged itself (AUTH SE-3).
    if _now() - rotated.created_at <= REFRESH_REUSE_GRACE and not await db.scalar(
        select(
            exists().where(
                RotatedRefreshToken.session_id == rotated.session_id,
                RotatedRefreshToken.created_at > rotated.created_at,
            )
        )
    ):
        raise RefreshTokenRotatedError
    auth_session = await db.get(AuthSession, rotated.session_id, with_for_update=True)
    if auth_session is not None and not auth_session.is_revoked:
        _revoke(db, auth_session, SessionRevocationReason.REFRESH_TOKEN_REUSE)
        await end_for_auth_sessions(db, [auth_session.id])
        record_audit_event(
            db,
            "auth.refresh_token.reused",
            actor_user_id=auth_session.user_id,
            target_type="auth_session",
            target_id=auth_session.id,
            ip_address=origin.ip_address,
            request_id=origin.request_id,
        )
        await db.commit()
        log.warning("refresh_token_reused", session_id=str(auth_session.id))
    raise RefreshTokenReusedError


def check_csrf(auth_session: AuthSession, csrf_token: str | None) -> None:
    expected = auth_session.csrf_token_hash
    if not csrf_token or expected is None:
        raise CsrfError
    if not hmac.compare_digest(hash_token(csrf_token), expected):
        raise CsrfError


# --- authenticated requests ----------------------------------------------------------------


async def authenticate(
    db: AsyncSession, access_token: str, ip_address: IPAddress | None
) -> tuple[AuthSession, User]:
    """The session and user of a valid access token. One indexed lookup."""
    row = (
        await db.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.access_token_hash == hash_token(access_token))
        )
    ).first()
    if row is None:
        raise InvalidTokenError
    auth_session, user = row
    if auth_session.is_revoked or user.is_disabled:
        raise InvalidTokenError
    now = _now()
    if auth_session.access_expires_at <= now:
        raise TokenExpiredError
    if now - auth_session.last_seen_at >= LAST_SEEN_INTERVAL:
        await db.execute(
            update(AuthSession)
            .where(AuthSession.id == auth_session.id)
            .values(last_seen_at=now, ip_address=ip_address, updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        # Reflect the update without marking the object dirty.
        set_committed_value(auth_session, "last_seen_at", now)
        set_committed_value(auth_session, "ip_address", ip_address)
    return auth_session, user


async def revoke_session(
    db: AsyncSession,
    auth_session: AuthSession,
    reason: SessionRevocationReason,
    *,
    actor_user_id: uuid.UUID,
    client_ip: IPAddress | None,
    request_id: str | None,
) -> None:
    if auth_session.is_revoked:
        return
    _revoke(db, auth_session, reason)
    await end_for_auth_sessions(db, [auth_session.id])
    record_audit_event(
        db,
        "auth.session.revoked",
        actor_user_id=actor_user_id,
        target_type="auth_session",
        target_id=auth_session.id,
        ip_address=client_ip,
        request_id=request_id,
        details={"reason": reason.value},
    )
    await db.commit()


async def get_active_session(
    db: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
) -> AuthSession:
    """An active session of ``user_id``; other users' sessions are reported as not found."""
    auth_session = await db.scalar(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.refresh_expires_at > _now(),
        )
    )
    if auth_session is None:
        raise SessionNotFoundError
    return auth_session


async def list_active_sessions(
    db: AsyncSession, user_id: uuid.UUID, *, limit: int, after: uuid.UUID | None
) -> list[AuthSession]:
    """Active sessions of a user ordered by id (= creation time); ``limit + 1`` rows max."""
    statement = (
        select(AuthSession)
        .where(
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.refresh_expires_at > _now(),
        )
        .order_by(AuthSession.id)
        .limit(limit + 1)
    )
    if after is not None:
        statement = statement.where(AuthSession.id > after)
    return list((await db.scalars(statement)).all())


async def revoke_user_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
    reason: SessionRevocationReason,
    *,
    except_session_id: uuid.UUID | None = None,
) -> int:
    """Revoke every active session of a user (optionally keeping one) and close their
    sockets once the caller commits. Does not commit."""
    statement = (
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_reason=reason, updated_at=func.now())
        .returning(AuthSession.id)
    )
    if except_session_id is not None:
        statement = statement.where(AuthSession.id != except_session_id)
    revoked = (await db.execute(statement)).scalars().all()
    announce_sessions_ended(db, revoked, reason)
    await end_for_auth_sessions(db, revoked)
    return len(revoked)


async def _confirm_password(
    db: AsyncSession, limiter: RateLimiter, user: User, password: str
) -> None:
    """Check the account password inside a session; 5 failures per 15 minutes."""
    subject = str(user.id)
    await limiter.check(PASSWORD_CONFIRM_FAILURES, subject)
    await db.commit()  # no pooled connection is held while Argon2 runs
    if not (await verify_password(user.password_hash, password)).valid:
        await limiter.hit(PASSWORD_CONFIRM_FAILURES, subject)
        raise InvalidCurrentPasswordError
    await limiter.reset(PASSWORD_CONFIRM_FAILURES, subject)


def require_recent_password(auth_session: AuthSession) -> None:
    """Raise unless the password was entered in this session within the last 10 minutes."""
    verified = auth_session.password_verified_at
    if verified is None or _now() - verified > REAUTHENTICATION_WINDOW:
        raise ReauthenticationRequiredError


async def reauthenticate(
    db: AsyncSession,
    limiter: RateLimiter,
    *,
    user: User,
    auth_session: AuthSession,
    password: str,
    origin: RequestOrigin,
) -> None:
    """Confirm the password in a running session, for sensitive operations."""
    await _confirm_password(db, limiter, user, password)
    auth_session.password_verified_at = _now()
    await unlock_profiles(
        db, limiter, user.id, ip_address=origin.ip_address, request_id=origin.request_id
    )
    record_audit_event(
        db,
        "auth.reauthenticated",
        actor_user_id=user.id,
        target_type="auth_session",
        target_id=auth_session.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
    )
    await db.commit()


async def change_own_password(
    db: AsyncSession,
    limiter: RateLimiter,
    *,
    user: User,
    current_session: AuthSession,
    current_password: str,
    new_password: str,
    origin: RequestOrigin,
    server_name: str | None = None,
) -> None:
    """Self-service password change; every other session of the user is signed out."""
    await _confirm_password(db, limiter, user, current_password)
    if same_password(new_password, current_password):
        msg = "The new password must differ from the current one."
        raise WeakPasswordError(msg)
    check_password_policy(
        new_password, username=user.username, role=user.role, server_name=server_name
    )
    user.password_hash = await hash_password(new_password)
    user.password_change_required = False
    current_session.password_verified_at = _now()
    await unlock_profiles(
        db, limiter, user.id, ip_address=origin.ip_address, request_id=origin.request_id
    )
    revoked = await revoke_user_sessions(
        db,
        user.id,
        SessionRevocationReason.PASSWORD_CHANGED,
        except_session_id=current_session.id,
    )
    record_audit_event(
        db,
        "user.password.changed",
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details={"sessions_revoked": revoked},
    )
    await db.commit()
