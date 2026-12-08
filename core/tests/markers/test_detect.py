from __future__ import annotations

from pathlib import Path

import pytest

import framehall.markers.detect as detect_module
from framehall.markers import (
    DEFAULT_SETTINGS,
    DetectionSettings,
    EpisodeAudio,
    Fingerprint,
    Marker,
    MarkerKind,
    MarkerSource,
    combine_markers,
    detect_season,
    fingerprint_episode,
)
from framehall.markers.detect import FINGERPRINT_LEAD_SECONDS
from framehall.media import MediaTools
from tests.markers.synthetic import copy_of, noise, points_for, window

THEME = noise(points_for(40), seed=100)
CREDITS = noise(points_for(50), seed=200)
DURATION = 1500.0
TOLERANCE = 0.5


def _episode(
    number: int,
    intro_at: float | None,
    *,
    credits: bool = True,
    duration: float = DURATION,
) -> EpisodeAudio:
    seed = number * 1000
    intro_length = points_for(375)
    if intro_at is None:
        intro = window(0, noise(intro_length, seed + 1))
    else:
        before = noise(points_for(intro_at), seed + 2)
        theme = copy_of(THEME, seed + 3)
        intro = window(0, before, theme, noise(intro_length - len(before) - len(theme), seed + 4))
    credits_start = duration - 360
    tail = copy_of(CREDITS, seed + 5) if credits else noise(len(CREDITS), seed + 6)
    ending = window(credits_start, noise(points_for(360) - len(tail), seed + 7), tail)
    return EpisodeAudio(f"e{number}", duration, intro, ending)


def _marker(markers: tuple[Marker, ...], kind: MarkerKind) -> Marker | None:
    return next((marker for marker in markers if marker.kind is kind), None)


def test_intro_and_credits_of_a_season() -> None:
    offsets = [95.0, 60.5, 120.0, 75.25, 88.0, 101.0]
    found = detect_season([_episode(number, at) for number, at in enumerate(offsets, 1)])
    assert set(found) == {f"e{number}" for number in range(1, 7)}
    for number, at in enumerate(offsets, 1):
        intro = _marker(found[f"e{number}"], MarkerKind.INTRO)
        credits = _marker(found[f"e{number}"], MarkerKind.CREDITS)
        assert intro is not None
        assert credits is not None
        # Synthetic values have no look-ahead, so the lead correction shows up
        # as a late start here.
        assert intro.start_seconds == pytest.approx(at + FINGERPRINT_LEAD_SECONDS, abs=TOLERANCE)
        assert intro.end_seconds == pytest.approx(at + 40, abs=TOLERANCE)
        assert intro.source is MarkerSource.FINGERPRINT
        assert intro.confidence == 1.0
        assert credits.end_seconds == DURATION  # snapped to the end of the file
        assert credits.start_seconds == pytest.approx(
            DURATION - 50 + FINGERPRINT_LEAD_SECONDS, abs=TOLERANCE
        )


def test_episode_without_the_intro() -> None:
    episodes = [_episode(1, None), *(_episode(number, 30.0) for number in range(2, 6))]
    found = detect_season(episodes)
    assert _marker(found["e1"], MarkerKind.INTRO) is None
    assert _marker(found["e1"], MarkerKind.CREDITS) is not None
    for key in ("e2", "e3", "e4", "e5"):
        intro = _marker(found[key], MarkerKind.INTRO)
        assert intro is not None
        # Each was also compared with e1: three of four comparisons agree.
        assert intro.confidence == 0.75


def test_a_stretch_shared_with_too_few_neighbours_is_dropped() -> None:
    lonely = noise(points_for(30), seed=300)
    first = EpisodeAudio(
        "a", DURATION, window(0, noise(points_for(10), 301), lonely, noise(points_for(300), 302))
    )
    others = [
        EpisodeAudio(
            "b",
            DURATION,
            window(
                0, noise(points_for(50), 303), copy_of(lonely, 304), noise(points_for(300), 305)
            ),
        ),
        *(
            EpisodeAudio(key, DURATION, window(0, noise(points_for(360), seed)))
            for key, seed in (("c", 306), ("d", 307), ("e", 308))
        ),
    ]
    found = detect_season([first, *others])
    # "a" shares the stretch with one of four neighbours: below the 50 % agreement.
    assert found["a"] == ()
    # "b" compared with a, c, d, e: one of four as well.
    assert found["b"] == ()
    lenient = detect_season([first, *others], DetectionSettings(min_agreement=0.25))
    assert _marker(lenient["a"], MarkerKind.INTRO) is not None


def test_two_episode_season_and_missing_fingerprints() -> None:
    found = detect_season(
        [
            _episode(1, 0.5, duration=1500.0),
            _episode(2, 50.0, duration=1501.5),
            EpisodeAudio("broken", 1500.0),
        ]
    )
    intro = _marker(found["e1"], MarkerKind.INTRO)
    assert intro is not None
    assert intro.start_seconds == 0.0  # within three seconds of the start
    assert found["broken"] == ()
    credits = _marker(found["e2"], MarkerKind.CREDITS)
    assert credits is not None
    assert credits.end_seconds == pytest.approx(1501.5, abs=TOLERANCE)


def test_the_same_file_twice_is_not_an_intro() -> None:
    same = window(0, noise(points_for(375), 400))
    found = detect_season([EpisodeAudio("x", DURATION, same), EpisodeAudio("y", DURATION, same)])
    assert found == {"x": (), "y": ()}


def test_empty_and_single_episode_seasons() -> None:
    assert detect_season([]) == {}
    assert detect_season([_episode(1, 30.0)]) == {"e1": ()}


@pytest.mark.parametrize(
    "changes",
    [
        {"min_intro_seconds": 0},
        {"min_intro_seconds": 200},
        {"min_credits_seconds": 400},
        {"partners_per_episode": 0},
        {"partners_per_episode": 11},
        {"min_agreement": 0},
        {"min_agreement": 1.5},
    ],
)
def test_invalid_settings(changes: dict[str, float]) -> None:
    values = {
        "min_intro_seconds": DEFAULT_SETTINGS.min_intro_seconds,
        "max_intro_seconds": DEFAULT_SETTINGS.max_intro_seconds,
        "min_credits_seconds": DEFAULT_SETTINGS.min_credits_seconds,
        "max_credits_seconds": DEFAULT_SETTINGS.max_credits_seconds,
        "partners_per_episode": DEFAULT_SETTINGS.partners_per_episode,
        "min_agreement": DEFAULT_SETTINGS.min_agreement,
        **changes,
    }
    with pytest.raises(ValueError, match="must"):
        DetectionSettings(**values)  # type: ignore[arg-type]


def _range(kind: MarkerKind, start: float, end: float, source: MarkerSource) -> Marker:
    return Marker(kind=kind, start_seconds=start, end_seconds=end, source=source, confidence=1.0)


def test_combine_markers_prefers_earlier_sources() -> None:
    manual = (_range(MarkerKind.INTRO, 61, 120, MarkerSource.MANUAL),)
    chapters = (
        _range(MarkerKind.INTRO, 60, 121, MarkerSource.CHAPTERS),
        _range(MarkerKind.RECAP, 0, 45, MarkerSource.CHAPTERS),
    )
    detected = (
        _range(MarkerKind.INTRO, 58, 119, MarkerSource.FINGERPRINT),
        _range(MarkerKind.CREDITS, 1400, 1500, MarkerSource.FINGERPRINT),
    )
    assert combine_markers(manual, chapters, detected) == (
        chapters[1],
        manual[0],
        detected[1],
    )
    assert combine_markers() == ()


async def test_fingerprint_episode_fingerprints_both_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[float, float, int, float]] = []

    async def fake(
        tools: MediaTools,
        path: Path,
        *,
        start: float,
        duration: float,
        audio_index: int,
        time_limit: float,
    ) -> Fingerprint | None:
        calls.append((start, duration, audio_index, time_limit))
        return None if start > 0 else Fingerprint(start, (1, 2, 3))

    monkeypatch.setattr(detect_module, "audio_fingerprint", fake)
    tools = MediaTools()
    audio = await fingerprint_episode(
        tools, "v1", Path("/m/e.mkv"), 2700.0, audio_index=2, time_limit=60
    )
    assert calls == [(0.0, 600.0, 2, 60), (2340.0, 360.0, 2, 60)]
    assert audio == EpisodeAudio("v1", 2700.0, Fingerprint(0.0, (1, 2, 3)), None)
    calls.clear()
    short = await fingerprint_episode(tools, "v2", Path("/m/e.mkv"), 10.0)
    assert calls == []
    assert short == EpisodeAudio("v2", 10.0)
