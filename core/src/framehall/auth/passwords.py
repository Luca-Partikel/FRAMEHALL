"""Password and PIN hashing with Argon2id (ADR-0006) and the password policy.

Hashing is CPU and memory bound (tens of milliseconds, 64 MiB), so the async
helpers run it in a small dedicated thread pool: at most ``min(CPUs, 4)``
hashes run at once, which bounds memory use under a burst of logins.
Parameters are the argon2-cffi defaults, the RFC 9106 "low memory" profile
(t=3, m=64 MiB, p=4); when they change, ``verify_password`` reports that the
stored hash needs rehashing and the login flow replaces it.

Secrets are NFKC-normalised before hashing, so the same password typed on
different keyboards or platforms (composed or decomposed characters) matches.

At most ``MAX_WAITING_HASHES`` hashes may be queued or running per process;
beyond that requests fail fast with ``503 server_busy`` instead of piling up
work (and memory) during a flood of logins.
"""

from __future__ import annotations

import asyncio
import os
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from framehall.api.errors import AppError
from framehall.users.models import UserRole

# Password policy. Long passphrases are encouraged; the upper bound only stops
# absurd inputs from costing hashing time. Administrators need longer
# passwords (NIST SP 800-63B-4 asks for 15 characters for single-factor use).
PASSWORD_MIN_LENGTH = 12
ADMIN_PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 256
_ADMIN_ROLES = frozenset({UserRole.SUPERADMIN, UserRole.ADMIN})
_FORBIDDEN_PARTS = ("framehall",)

MAX_WAITING_HASHES = 64

_hasher = PasswordHasher()
_executor = ThreadPoolExecutor(
    max_workers=min(os.cpu_count() or 1, 4), thread_name_prefix="framehall-argon2"
)
_waiting = 0


class WeakPasswordError(AppError):
    def __init__(self, detail: str) -> None:
        super().__init__(422, "weak_password", detail)


class HashingBusyError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "server_busy",
            "Too many sign-ins are being checked right now. Try again shortly.",
            headers={"Retry-After": "1"},
        )


@dataclass(frozen=True, slots=True)
class Verification:
    valid: bool
    needs_rehash: bool = False


def minimum_length(role: UserRole) -> int:
    return ADMIN_PASSWORD_MIN_LENGTH if role in _ADMIN_ROLES else PASSWORD_MIN_LENGTH


def check_password_policy(password: str, *, username: str, role: UserRole) -> None:
    """Raise ``WeakPasswordError`` (422 ``weak_password``) for a password that breaks the policy."""
    required = minimum_length(role)
    if len(password) < required:
        msg = f"The password must have at least {required} characters for this role."
        raise WeakPasswordError(msg)
    lowered = password.casefold()
    if username.casefold() in lowered or any(part in lowered for part in _FORBIDDEN_PARTS):
        msg = "The password must not contain the username or the product name."
        raise WeakPasswordError(msg)


def _normalize(secret: str) -> str:
    return unicodedata.normalize("NFKC", secret)


def hash_secret(secret: str) -> str:
    """Argon2id hash in PHC string format."""
    return _hasher.hash(_normalize(secret))


def verify_secret(stored_hash: str, secret: str) -> Verification:
    """Check ``secret`` against ``stored_hash``. Malformed hashes never verify."""
    try:
        _hasher.verify(stored_hash, _normalize(secret))
    except VerifyMismatchError:
        return Verification(valid=False)
    except (VerificationError, InvalidHashError):
        return Verification(valid=False)
    return Verification(valid=True, needs_rehash=_hasher.check_needs_rehash(stored_hash))


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_secret("framehall-timing-equaliser")


async def _in_pool[T](function: Callable[..., T], *args: str) -> T:
    """Run ``function`` in the hashing pool, or fail fast when too much work waits."""
    # One counter per process, only touched on the event loop thread.
    global _waiting
    if _waiting >= MAX_WAITING_HASHES:
        raise HashingBusyError
    _waiting += 1
    try:
        return await asyncio.get_running_loop().run_in_executor(_executor, function, *args)
    finally:
        _waiting -= 1


async def hash_password(password: str) -> str:
    return await _in_pool(hash_secret, password)


async def verify_password(stored_hash: str | None, password: str) -> Verification:
    """Verify a password; with ``stored_hash=None`` (unknown user) do the same work and fail.

    Running a full verification for unknown usernames keeps the response time
    from revealing which usernames exist.
    """
    if stored_hash is None:
        await _in_pool(_verify_unknown_user, password)
        return Verification(valid=False)
    return await _in_pool(verify_secret, stored_hash, password)


def _verify_unknown_user(password: str) -> None:
    verify_secret(_dummy_hash(), password)
