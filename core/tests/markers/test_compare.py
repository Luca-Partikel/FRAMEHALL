from __future__ import annotations

import pytest

from framehall.markers import SECONDS_PER_POINT, find_shared_segment
from tests.markers.synthetic import copy_of, noise, points_for, window

THEME = noise(points_for(30), seed=1)


def test_shared_stretch_at_different_offsets() -> None:
    first = window(0, noise(points_for(12), 10), THEME, noise(points_for(40), 11))
    second = window(0, noise(points_for(3), 20), copy_of(THEME, 21), noise(points_for(60), 22))
    shared = find_shared_segment(first, second)
    assert shared is not None
    assert shared.first_start == pytest.approx(12, abs=2 * SECONDS_PER_POINT)
    assert shared.second_start == pytest.approx(3, abs=2 * SECONDS_PER_POINT)
    assert shared.duration_seconds == pytest.approx(30, abs=2 * SECONDS_PER_POINT)
    assert shared.second_end - shared.second_start == pytest.approx(shared.duration_seconds)
    assert shared.matching_fraction > 0.95


def test_times_are_absolute_file_times() -> None:
    first = window(1000, noise(points_for(20), 30), THEME)
    second = window(2000, THEME, noise(points_for(20), 31))
    shared = find_shared_segment(first, second)
    assert shared is not None
    assert shared.first_start == pytest.approx(1020, abs=2 * SECONDS_PER_POINT)
    assert shared.second_start == pytest.approx(2000, abs=2 * SECONDS_PER_POINT)


def test_unrelated_audio_shares_nothing() -> None:
    first = window(0, noise(points_for(120), 40))
    second = window(0, noise(points_for(120), 41))
    assert find_shared_segment(first, second) is None


def test_short_matches_do_not_count() -> None:
    jingle = noise(points_for(6), 50)
    first = window(0, noise(points_for(20), 51), jingle, noise(points_for(20), 52))
    second = window(0, noise(points_for(5), 53), jingle, noise(points_for(20), 54))
    assert find_shared_segment(first, second) is None
    assert find_shared_segment(first, second, min_seconds=5) is not None


def test_heavy_bit_errors_are_not_a_match() -> None:
    first = window(0, THEME)
    second = window(0, copy_of(THEME, 60, max_flips=40))
    assert find_shared_segment(first, second) is None


def test_short_gaps_are_bridged_and_long_gaps_split() -> None:
    part_one, part_two = THEME[: points_for(15)], THEME[points_for(15) :]
    bridged = window(0, part_one, noise(points_for(1), 70), part_two)
    split = window(0, part_one, noise(points_for(6), 71), part_two)
    # The second file has the gap at the same place, with other audio in it.
    reference_bridged = window(0, copy_of(part_one, 72), noise(points_for(1), 73), part_two)
    reference_split = window(0, copy_of(part_one, 74), noise(points_for(6), 75), part_two)
    whole = find_shared_segment(bridged, reference_bridged)
    assert whole is not None
    assert whole.duration_seconds == pytest.approx(31, abs=1)
    longest = find_shared_segment(split, reference_split)
    assert longest is not None
    assert longest.duration_seconds == pytest.approx(15, abs=1)


def test_silence_and_too_short_windows() -> None:
    silence = window(0, [0] * points_for(60))
    assert find_shared_segment(silence, window(0, [0] * 4)) is None
    assert find_shared_segment(window(0, []), window(0, THEME)) is None
