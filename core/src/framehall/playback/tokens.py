"""Stream tokens: the secret in a playback session's media URLs (Security ST-2).

``/api/v1/stream/{session_id}/{token}/...``: players (AVPlayer, AirPlay,
hls.js) request playlists and segments without our headers, and relative
playlist URLs keep the token. It carries 256 random bits behind the ``fhp_``
prefix; only its SHA-256 is stored and looked up. Every refusal gives the
caller the same ``None``, so a response never tells which part was wrong.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.models import AuthSession
from framehall.auth.rate_limit import Limit, RateLimiter
from framehall.auth.tokens import hash_token, new_token
from framehall.playback.models import PlaybackSession, PlaybackState

STREAM_TOKEN_PREFIX = "fhp_"  # noqa: S105 - the public kind prefix, not a secret
# 4 prefix characters and 43 for 32 random bytes in URL-safe Base64.
STREAM_TOKEN_LENGTH = 47
# A session nobody requested anything from for this long has ended (ST-4).
IDLE_TIMEOUT = timedelta(minutes=30)
# Stream requests that found no session, per client address (ST-7). Players
# never miss: a miss is a guess, an ended session, or a copied old URL.
STREAM_MISSES_PER_CLIENT = Limit("stream-miss", attempts=30, window_seconds=60)


def new_stream_token() -> tuple[str, bytes]:
    """A new token and the digest to store; the plain token exists only here."""
    token = new_token(STREAM_TOKEN_PREFIX)
    return token, hash_token(token)


def looks_like_stream_token(value: str) -> bool:
    return len(value) == STREAM_TOKEN_LENGTH and value.startswith(STREAM_TOKEN_PREFIX)


def _now() -> datetime:
    return datetime.now(UTC)


async def resolve_stream(
    db: AsyncSession, session_id: uuid.UUID, token: str, *, now: datetime | None = None
) -> PlaybackSession | None:
    """The live playback session that ``token`` opens, or ``None``.

    ``None`` for a wrong token or an unknown session, and for a session that
    ended, passed its absolute limit or was idle for 30 minutes, whose
    sign-in session was revoked or expired, or whose sign-in session has
    another profile active by now (ST-4, ST-5). Read only: the stream router
    writes ``last_request_at`` (at most every 30 seconds).
    """
    if not looks_like_stream_token(token):
        return None
    now = now or _now()
    return await db.scalar(
        select(PlaybackSession)
        .join(AuthSession, AuthSession.id == PlaybackSession.auth_session_id)
        .where(
            PlaybackSession.token_hash == hash_token(token),
            PlaybackSession.id == session_id,
            PlaybackSession.state != PlaybackState.ENDED,
            PlaybackSession.expires_at > now,
            PlaybackSession.last_request_at > now - IDLE_TIMEOUT,
            AuthSession.revoked_at.is_(None),
            AuthSession.refresh_expires_at > now,
            AuthSession.expires_at > now,
            AuthSession.profile_id == PlaybackSession.profile_id,
        )
    )


async def resolve_stream_request(
    db: AsyncSession,
    limiter: RateLimiter,
    client_subject: str,
    session_id: uuid.UUID,
    token: str,
) -> PlaybackSession | None:
    """:func:`resolve_stream` with a per-client limit on misses (ST-7).

    ``client_subject`` is ``RequestOrigin.rate_limit_subject``. A valid token
    is always served: devices behind one address (a household behind NAT)
    share the limit, and one player retrying an ended session must not stop
    the others (Security PB-2). Tokens carry 256 random bits, so the limit
    is about load, not guessing. Each miss is counted; past the limit a miss
    gets ``429 rate_limited``, and without Redis ``503`` (the limiter never
    fails open). Malformed tokens never reach the database.
    """
    session = await resolve_stream(db, session_id, token)
    if session is None:
        await limiter.hit(STREAM_MISSES_PER_CLIENT, client_subject)
    return session
