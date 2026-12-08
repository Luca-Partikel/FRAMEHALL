"""Password and PIN hashing with Argon2id (ADR-0006).

Hashing is CPU and memory bound (tens of milliseconds), so the async helpers
run it in a worker thread instead of blocking the event loop. Parameters are
the argon2-cffi defaults, the RFC 9106 "low memory" profile (t=3, m=64 MiB,
p=4); when they change, ``verify_password`` reports that the stored hash
needs rehashing and the login flow replaces it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Policy for account passwords. Long passphrases are encouraged; the upper
# bound only stops absurd inputs from costing hashing time.
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256

_hasher = PasswordHasher()


@dataclass(frozen=True, slots=True)
class Verification:
    valid: bool
    needs_rehash: bool = False


def hash_secret(secret: str) -> str:
    """Argon2id hash in PHC string format."""
    return _hasher.hash(secret)


def verify_secret(stored_hash: str, secret: str) -> Verification:
    """Check ``secret`` against ``stored_hash``. Malformed hashes never verify."""
    try:
        _hasher.verify(stored_hash, secret)
    except VerifyMismatchError:
        return Verification(valid=False)
    except (VerificationError, InvalidHashError):
        return Verification(valid=False)
    return Verification(valid=True, needs_rehash=_hasher.check_needs_rehash(stored_hash))


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_secret("framehall-timing-equaliser")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(hash_secret, password)


async def verify_password(stored_hash: str | None, password: str) -> Verification:
    """Verify a password; with ``stored_hash=None`` (unknown user) do the same work and fail.

    Running a full verification for unknown usernames keeps the response time
    from revealing which usernames exist.
    """
    if stored_hash is None:
        await asyncio.to_thread(verify_secret, _dummy_hash(), password)
        return Verification(valid=False)
    return await asyncio.to_thread(verify_secret, stored_hash, password)
