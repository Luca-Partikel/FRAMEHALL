"""Fixed-window rate limits stored in Redis (ADR-0006).

Each limit is a counter that expires at the end of its window. Counters are
plain Redis keys, so losing Redis resets them; no durable state lives here.
When Redis is unreachable the limiter raises ``RateLimiterUnavailableError``
and the protected endpoints answer 503 instead of running without brute-force
protection.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from framehall.api.errors import AppError

log = structlog.get_logger(__name__)

KEY_PREFIX = "framehall:ratelimit:"

# INCR the counter, start the window on the first hit, return count and TTL.
_HIT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""

# Take back one counted attempt, without creating or reviving an expired counter.
_RELEASE_SCRIPT = """
local count = tonumber(redis.call('GET', KEYS[1]) or '0')
if count > 0 then
  return redis.call('DECR', KEYS[1])
end
return 0
"""


@dataclass(frozen=True, slots=True)
class Limit:
    """``attempts`` per ``window_seconds`` for one kind of request."""

    name: str
    attempts: int
    window_seconds: int


# Attempts per client address: every login attempt counts.
LOGIN_PER_CLIENT = Limit("login-client", attempts=20, window_seconds=15 * 60)
# Failed logins per account and client address; a success clears the counter.
LOGIN_FAILURES_PER_ACCOUNT = Limit("login-account", attempts=10, window_seconds=15 * 60)
REFRESH_PER_CLIENT = Limit("refresh-client", attempts=60, window_seconds=60)
SETUP_PER_CLIENT = Limit("setup-client", attempts=10, window_seconds=15 * 60)
# Wrong passwords entered inside a session (password change and
# re-authentication): a stolen session must not become a password oracle.
PASSWORD_CONFIRM_FAILURES = Limit("password-confirm", attempts=5, window_seconds=15 * 60)
# Profile PINs (AUTH_REQUIREMENTS RL-4): 5 wrong PINs lock the profile in that
# session for 15 minutes; 10 within 24 hours lock it until the account
# password is entered again (``profiles.pin_locked_at``). Every PIN attempt is
# counted before it is verified; a correct one is taken back afterwards.
PIN_FAILURES_PER_SESSION = Limit("pin-session", attempts=5, window_seconds=15 * 60)
PIN_FAILURES_PER_PROFILE = Limit("pin-profile", attempts=10, window_seconds=24 * 60 * 60)


class RateLimiterUnavailableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "rate_limiter_unavailable",
            "Sign-in is temporarily unavailable. Try again shortly.",
        )


class RateLimitedError(AppError):
    def __init__(self, retry_after: int) -> None:
        super().__init__(
            429,
            "rate_limited",
            "Too many attempts. Try again later.",
            headers={"Retry-After": str(max(retry_after, 1))},
        )
        self.retry_after = max(retry_after, 1)


def _key(limit: Limit, subject: str) -> str:
    # Hash the subject: usernames and addresses do not end up as Redis key names.
    digest = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]
    return f"{KEY_PREFIX}{limit.name}:{digest}"


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._hit = redis.register_script(_HIT_SCRIPT)
        self._release = redis.register_script(_RELEASE_SCRIPT)

    async def count(self, limit: Limit, subject: str) -> tuple[int, int]:
        """Count an attempt and return the count and the seconds left in the window.

        Unlike ``hit`` this never raises ``RateLimitedError``: callers that must
        count several limits before deciding (PIN entry) compare the counts.
        """
        try:
            count, ttl = await self._hit(keys=[_key(limit, subject)], args=[limit.window_seconds])
        except RedisError as exc:
            log.error("rate_limiter_unavailable", limit=limit.name, error=type(exc).__name__)
            raise RateLimiterUnavailableError from exc
        return int(count), int(ttl)

    async def release(self, limit: Limit, subject: str) -> None:
        """Take back one attempt counted with ``count`` (it turned out to be no failure)."""
        try:
            await self._release(keys=[_key(limit, subject)])
        except RedisError as exc:
            # The counter expires on its own; a failed release only counts one attempt too many.
            log.warning("rate_limit_release_failed", limit=limit.name, error=type(exc).__name__)

    async def hit(self, limit: Limit, subject: str) -> int:
        """Count an attempt and return the count; raise ``RateLimitedError`` beyond the limit."""
        try:
            count, ttl = await self._hit(keys=[_key(limit, subject)], args=[limit.window_seconds])
        except RedisError as exc:
            log.error("rate_limiter_unavailable", limit=limit.name, error=type(exc).__name__)
            raise RateLimiterUnavailableError from exc
        if int(count) > limit.attempts:
            log.warning("rate_limited", limit=limit.name)
            raise RateLimitedError(int(ttl))
        return int(count)

    async def check(self, limit: Limit, subject: str) -> None:
        """Raise ``RateLimitedError`` if the limit is already used up, without counting."""
        key = _key(limit, subject)
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.get(key)
                pipe.ttl(key)
                raw_count, ttl = await pipe.execute()
        except RedisError as exc:
            log.error("rate_limiter_unavailable", limit=limit.name, error=type(exc).__name__)
            raise RateLimiterUnavailableError from exc
        if raw_count is not None and int(raw_count) >= limit.attempts:
            log.warning("rate_limited", limit=limit.name)
            raise RateLimitedError(int(ttl) if int(ttl) > 0 else limit.window_seconds)

    async def reset(self, limit: Limit, subject: str) -> None:
        try:
            await self._redis.delete(_key(limit, subject))
        except RedisError as exc:
            # The counter expires on its own; a failed reset only delays the user.
            log.warning("rate_limit_reset_failed", limit=limit.name, error=type(exc).__name__)
