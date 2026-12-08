"""UUID version 7 identifiers (RFC 9562).

Layout: 48-bit Unix timestamp in milliseconds, 4-bit version, 12-bit
sub-millisecond counter, 2-bit variant, 62 random bits. The counter makes ids
generated in one process strictly increasing, which keeps B-tree inserts
local. Python 3.14 adds ``uuid.uuid7``; this implementation serves 3.13.
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid

_COUNTER_MAX = 0xFFF
_lock = threading.Lock()
_last_ms = -1
_counter = 0


def uuid7() -> uuid.UUID:
    """Return a new, monotonically increasing UUIDv7."""
    global _last_ms, _counter
    with _lock:
        now_ms = time.time_ns() // 1_000_000
        if now_ms > _last_ms:
            _last_ms = now_ms
            # Start below the midpoint so many ids fit into one millisecond.
            _counter = secrets.randbelow(_COUNTER_MAX // 2)
        else:
            _counter += 1
            if _counter > _COUNTER_MAX:
                # Counter exhausted: borrow the next millisecond.
                _last_ms += 1
                _counter = secrets.randbelow(_COUNTER_MAX // 2)
        timestamp = _last_ms
        counter = _counter

    rand_b = secrets.randbits(62)
    value = (timestamp & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= counter << 64
    value |= 0b10 << 62
    value |= rand_b
    return uuid.UUID(int=value)


def uuid7_timestamp_ms(value: uuid.UUID) -> int:
    """Unix timestamp in milliseconds encoded in a UUIDv7."""
    return value.int >> 80
