"""Reading typed values out of untrusted provider JSON.

Provider responses are decoded JSON of unknown shape. These helpers return a
value only when it has the expected type and range, so a provider that
changes its format, or a hostile response, yields missing fields instead of
exceptions or wrong types. Text is trimmed and length-limited, without control
characters or direction overrides (:func:`framehall.metadata.text.strip_unsafe`);
URLs are built only from checked parts.
"""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Any, Final

from framehall.metadata.models import MAX_OVERVIEW_LENGTH, MAX_TITLE_LENGTH
from framehall.metadata.text import strip_unsafe

MAX_ITEMS: Final = 200
_TAG: Final = re.compile(r"<[^<>]{0,300}>")
_BLOCK_END: Final = re.compile(r"</(?:p|div|li|h[1-6])\s*>|<br\s*/?>", re.IGNORECASE)
_LANGUAGE: Final = re.compile(r"[a-z]{2}")
_COUNTRY: Final = re.compile(r"[A-Z]{2}")


def obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def items(value: Any, limit: int = MAX_ITEMS) -> list[dict[str, Any]]:
    """The objects in a list (other entries are dropped), at most ``limit``."""
    if not isinstance(value, list):
        return []
    return [entry for entry in value[:limit] if isinstance(entry, dict)]


def text(source: dict[str, Any], key: str, limit: int = MAX_TITLE_LENGTH) -> str | None:
    """A single-line string: whitespace collapsed, trimmed, cut at ``limit``."""
    value = source.get(key)
    if not isinstance(value, str):
        return None
    cleaned = " ".join(strip_unsafe(value[: limit * 4]).split())
    return cleaned[:limit] or None


def long_text(source: dict[str, Any], key: str, limit: int = MAX_OVERVIEW_LENGTH) -> str | None:
    """A multi-line string with lines trimmed, blank runs reduced, cut at ``limit``."""
    value = source.get(key)
    if not isinstance(value, str):
        return None
    return _normalise_lines(value, limit)


def _normalise_lines(value: str, limit: int) -> str | None:
    lines = [" ".join(line.split()) for line in strip_unsafe(value).strip().splitlines()]
    paragraphs: list[str] = []
    for line in lines:
        if line or (paragraphs and paragraphs[-1]):
            paragraphs.append(line)
    return "\n".join(paragraphs).strip()[:limit] or None


def html_text(source: dict[str, Any], key: str, limit: int = MAX_OVERVIEW_LENGTH) -> str | None:
    """Plain text from a small HTML fragment (TVmaze summaries); tags are removed."""
    value = source.get(key)
    if not isinstance(value, str):
        return None
    with_breaks = _BLOCK_END.sub("\n", value[: limit * 2])
    return _normalise_lines(html.unescape(_TAG.sub("", with_breaks)), limit)


def integer(
    source: dict[str, Any], key: str, *, minimum: int = 0, maximum: int = 10**9
) -> int | None:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if minimum <= value <= maximum else None


def number(
    source: dict[str, Any], key: str, *, minimum: float = 0.0, maximum: float = 1e9
) -> float | None:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    result = float(value)
    return result if minimum <= result <= maximum else None


def day(source: dict[str, Any], key: str) -> date | None:
    value = source.get(key)
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def identifier(source: dict[str, Any], key: str) -> str | None:
    """A positive integer id as text (provider ids are numeric)."""
    value = integer(source, key, minimum=1, maximum=10**12)
    return str(value) if value is not None else None


def language_code(source: dict[str, Any], key: str) -> str | None:
    value = source.get(key)
    if isinstance(value, str) and _LANGUAGE.fullmatch(value):
        return value
    return None


def country_code(value: Any) -> str | None:
    if isinstance(value, str) and _COUNTRY.fullmatch(value):
        return value
    return None


def names(value: Any, key: str = "name", limit: int = 30) -> tuple[str, ...]:
    """Unique ``name`` texts of a list of objects, in order."""
    found: list[str] = []
    for entry in items(value):
        name = text(entry, key)
        if name is not None and name not in found:
            found.append(name)
    return tuple(found[:limit])
