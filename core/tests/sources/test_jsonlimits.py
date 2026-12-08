"""JSON nesting limits that do not depend on the Python version."""

from __future__ import annotations

import json

import pytest

from framehall.sources.jsonlimits import MAX_NESTING, nesting_exceeds


def nested(depth: int) -> object:
    value: object = "leaf"
    for level in range(depth):
        value = [value] if level % 2 else {"k": value}
    return value


@pytest.mark.parametrize(
    ("value", "limit", "expected"),
    [
        ("text", 0, False),
        (42, 0, False),
        ([], 0, True),
        ([], 1, False),
        (["a", "b"], 1, False),
        ([["a"]], 1, True),
        ({"a": {"b": [1]}}, 3, False),
        ({"a": {"b": [1]}}, 2, True),
        ([1, [2, [3, [4]]], 5], 4, False),
        ([1, [2, [3, [4]]], 5], 3, True),
    ],
)
def test_nesting_exceeds(value: object, limit: int, expected: bool) -> None:
    assert nesting_exceeds(value, limit) is expected


def test_deep_documents_are_walked_without_recursion() -> None:
    deep: list[object] = []
    current = deep
    for _ in range(200_000):
        inner: list[object] = []
        current.append(inner)
        current = inner
    assert nesting_exceeds(deep)
    assert not nesting_exceeds(nested(MAX_NESTING))
    assert nesting_exceeds(nested(MAX_NESTING + 1))


def test_wide_documents_pass() -> None:
    assert not nesting_exceeds(json.loads(json.dumps([[str(i)] * 20 for i in range(10_000)])))


def test_negative_limits_are_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        nesting_exceeds([], -1)
