"""Finding the stretch of audio two fingerprints share.

1. Exact value matches between the two fingerprints vote for an alignment
   (the offset of one against the other); the most voted offsets are tried.
2. Along an alignment, a point matches when the two values differ in at most
   :data:`MAX_BIT_ERRORS` bits.
3. Single matching points also occur by chance (noise, silence), so a shared
   stretch is a run where at least :data:`MIN_DENSITY` of the points in a
   sliding window match. Runs closer than :data:`MAX_GAP_SECONDS` are joined.
4. The longest stretch over :data:`MIN_SHARED_SECONDS` wins; its edges are
   trimmed to the first and last matching point.

Pure Python on at most a few thousand points per window: a pair of
10-minute windows takes milliseconds.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from framehall.markers.fingerprint import SECONDS_PER_POINT, Fingerprint

MAX_BIT_ERRORS: Final = 6
MIN_DENSITY: Final = 0.7
WINDOW_POINTS: Final = 16  # about 2 seconds
MAX_GAP_SECONDS: Final = 2.0
MIN_SHARED_SECONDS: Final = 10.0
CANDIDATE_OFFSETS: Final = 8
_MAX_POSITIONS_PER_VALUE: Final = 32


@dataclass(frozen=True, slots=True)
class SharedSegment:
    """The same audio in both windows, as absolute times in each file."""

    first_start: float
    first_end: float
    second_start: float
    second_end: float
    matching_fraction: float

    @property
    def duration_seconds(self) -> float:
        return self.first_end - self.first_start


def _offsets(first: Sequence[int], second: Sequence[int]) -> list[int]:
    positions: dict[int, list[int]] = {}
    for index, value in enumerate(second):
        slots = positions.setdefault(value, [])
        if len(slots) < _MAX_POSITIONS_PER_VALUE:
            slots.append(index)
    votes: Counter[int] = Counter()
    for index, value in enumerate(first):
        for other in positions.get(value, ()):
            votes[index - other] += 1
    return [offset for offset, count in votes.most_common(CANDIDATE_OFFSETS) if count >= 2]


def _dense_runs(matches: Sequence[bool]) -> list[tuple[int, int]]:
    """Index ranges ``[start, end]`` where the sliding match density is high enough."""
    count = len(matches)
    if count < WINDOW_POINTS:
        return []
    dense = [False] * count
    running = sum(matches[:WINDOW_POINTS])
    for start in range(count - WINDOW_POINTS + 1):
        if start:
            running += matches[start + WINDOW_POINTS - 1] - matches[start - 1]
        if running >= MIN_DENSITY * WINDOW_POINTS:
            for index in range(start, start + WINDOW_POINTS):
                dense[index] = True
    runs: list[tuple[int, int]] = []
    max_gap = round(MAX_GAP_SECONDS / SECONDS_PER_POINT)
    for index, flag in enumerate(dense):
        if not flag:
            continue
        if runs and index - runs[-1][1] <= max_gap + 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    trimmed = []
    for start, end in runs:
        while start < end and not matches[start]:
            start += 1
        while end > start and not matches[end]:
            end -= 1
        trimmed.append((start, end))
    return trimmed


def find_shared_segment(
    first: Fingerprint, second: Fingerprint, *, min_seconds: float = MIN_SHARED_SECONDS
) -> SharedSegment | None:
    """The longest stretch of audio both fingerprints contain, or ``None``."""
    a, b = first.points, second.points
    best: SharedSegment | None = None
    for offset in _offsets(a, b):
        low = max(0, offset)
        high = min(len(a), len(b) + offset)
        if high - low < WINDOW_POINTS:
            continue
        matches = [
            (a[index] ^ b[index - offset]).bit_count() <= MAX_BIT_ERRORS
            for index in range(low, high)
        ]
        for start, end in _dense_runs(matches):
            length = (end - start + 1) * SECONDS_PER_POINT
            if length < min_seconds or (best is not None and length <= best.duration_seconds):
                continue
            fraction = sum(matches[start : end + 1]) / (end - start + 1)
            best = SharedSegment(
                first_start=first.time_of(low + start),
                first_end=first.time_of(low + end + 1),
                second_start=second.time_of(low + start - offset),
                second_end=second.time_of(low + end + 1 - offset),
                matching_fraction=round(fraction, 3),
            )
    return best
