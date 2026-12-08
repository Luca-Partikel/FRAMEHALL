"""Synthetic chromaprint values for comparison and detection tests.

Random 32-bit values stand in for audio: two random values almost never
differ in six bits or fewer, while a shared stretch is the same values with
a few flipped bits, as a re-encoded copy of the same audio gives.
"""

from __future__ import annotations

import random

from framehall.markers import SECONDS_PER_POINT, Fingerprint


def noise(count: int, seed: int) -> list[int]:
    generator = random.Random(seed)  # noqa: S311 - reproducible test data
    return [generator.getrandbits(32) for _ in range(count)]


def copy_of(points: list[int], seed: int, max_flips: int = 3) -> list[int]:
    """The same values with up to ``max_flips`` random bits flipped in each."""
    generator = random.Random(seed)  # noqa: S311 - reproducible test data
    result = []
    for value in points:
        for _ in range(generator.randint(0, max_flips)):
            value ^= 1 << generator.randrange(32)
        result.append(value)
    return result


def points_for(seconds: float) -> int:
    return round(seconds / SECONDS_PER_POINT)


def window(start_seconds: float, *parts: list[int]) -> Fingerprint:
    return Fingerprint(start_seconds, tuple(value for part in parts for value in part))
