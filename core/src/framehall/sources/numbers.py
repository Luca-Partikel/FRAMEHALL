"""Strict parsing of decimal numbers from untrusted text.

``str.isdigit()`` accepts characters such as ``"²"`` that ``int()`` refuses,
and ``int()`` accepts digits from other scripts, signs, underscores and
whitespace. Headers, cursors and provider data use plain ASCII digits only.
"""

from __future__ import annotations

from typing import Final

DEFAULT_MAX_DIGITS: Final = 18


def parse_decimal(value: str, *, max_digits: int = DEFAULT_MAX_DIGITS) -> int | None:
    """``value`` as an integer if it is 1 to ``max_digits`` ASCII digits, else ``None``."""
    if not 0 < len(value) <= max_digits or not value.isascii() or not value.isdigit():
        return None
    return int(value)
