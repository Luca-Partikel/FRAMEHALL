"""Limits for JSON from remote servers.

Python's JSON decoder has no nesting limit of its own: depending on the
Python version, deeply nested arrays raise ``RecursionError`` or decode
fine. Callers check decoded documents with ``nesting_exceeds`` so that the
result does not depend on the interpreter (security review M-1).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

MAX_NESTING: Final = 32
"""Deepest nesting of arrays and objects accepted by default."""


def nesting_exceeds(value: object, limit: int = MAX_NESTING) -> bool:
    """Whether arrays and objects in ``value`` are nested deeper than ``limit``.

    A top-level array or object has depth 1; scalars have depth 0. Walks
    iteratively, so a deep document cannot exhaust the stack here.
    """
    if limit < 0:
        msg = "limit must not be negative"
        raise ValueError(msg)
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        children: Iterable[object]
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth > limit:
            return True
        stack.extend((child, depth + 1) for child in children if isinstance(child, list | dict))
    return False
