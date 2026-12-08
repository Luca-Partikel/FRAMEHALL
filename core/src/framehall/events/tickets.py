"""One-time socket tickets for browsers (AUTH_REQUIREMENTS BR-6, THREAT_MODEL WS-01).

Studio cannot read its ``HttpOnly`` access token, so it asks for a ticket
over an authenticated REST call and sends that as the first socket message.
A ticket is single use, valid for 30 seconds and bound to the session. Only
its SHA-256 hash is stored, in Redis.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid

from redis.asyncio import Redis

TICKET_PREFIX = "fhw_"
TICKET_SECONDS = 30
_KEY_PREFIX = "framehall:events:ticket:"


def _key(ticket: str) -> str:
    return _KEY_PREFIX + hashlib.sha256(ticket.encode("utf-8")).hexdigest()


async def issue_ticket(redis: Redis, session_id: uuid.UUID) -> str:
    ticket = TICKET_PREFIX + secrets.token_urlsafe(32)
    await redis.set(_key(ticket), str(session_id), ex=TICKET_SECONDS)
    return ticket


async def redeem_ticket(redis: Redis, ticket: str) -> uuid.UUID | None:
    """The session of a valid ticket, which is used up; ``None`` for anything else."""
    if not ticket.startswith(TICKET_PREFIX) or len(ticket) > 100:
        return None
    value = await redis.getdel(_key(ticket))
    if value is None:
        return None
    return uuid.UUID(value.decode() if isinstance(value, bytes) else str(value))
