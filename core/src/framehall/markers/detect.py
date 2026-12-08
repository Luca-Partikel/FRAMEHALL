"""Intro and credits detection for the episodes of one season.

Every episode is fingerprinted twice (:func:`fingerprint_episode`): the
first quarter (at most 10 minutes) for the intro and the last 6 minutes for
the credits. Each episode is then compared with its neighbours in the season;
the stretch an episode shares with most of them is its intro (or credits).
Chapter names, where a file has them, win over detection
(:func:`combine_markers`).

Accuracy is about a second. A fingerprint value already reflects roughly
the next two seconds of audio, so shared stretches are found about that much
early; :data:`FINGERPRINT_LEAD_SECONDS` corrects the start for it. On test
audio the start is then within about half a second and the end up to about
a second late. Players offer a skip button; they never skip on their own based on
a detected (not chapter) marker unless the user asked for it.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from framehall.markers.compare import SharedSegment, find_shared_segment
from framehall.markers.fingerprint import (
    DEFAULT_TIME_LIMIT,
    Fingerprint,
    audio_fingerprint,
    credits_window,
    intro_window,
)
from framehall.markers.models import Marker, MarkerKind, MarkerSource
from framehall.media import MediaTools

type Region = Literal["intro", "credits"]

CLUSTER_TOLERANCE_SECONDS: Final = 3.0
FINGERPRINT_LEAD_SECONDS: Final = 2.0
"""How early a shared stretch is found; added to detected starts."""
SNAP_SECONDS: Final = 3.0
"""An intro starting this close to the file start starts at 0; credits ending
this close to the file end run to the end."""


@dataclass(frozen=True, slots=True)
class DetectionSettings:
    min_intro_seconds: float = 15.0
    max_intro_seconds: float = 150.0
    min_credits_seconds: float = 15.0
    max_credits_seconds: float = 360.0
    partners_per_episode: int = 4
    min_agreement: float = 0.5
    """Share of an episode's comparisons that must find the same stretch."""

    def __post_init__(self) -> None:
        if not 0 < self.min_intro_seconds < self.max_intro_seconds:
            msg = "intro limits must satisfy 0 < min < max"
            raise ValueError(msg)
        if not 0 < self.min_credits_seconds < self.max_credits_seconds:
            msg = "credits limits must satisfy 0 < min < max"
            raise ValueError(msg)
        if not 1 <= self.partners_per_episode <= 10:
            msg = "partners_per_episode must be between 1 and 10"
            raise ValueError(msg)
        if not 0 < self.min_agreement <= 1:
            msg = "min_agreement must be in (0, 1]"
            raise ValueError(msg)


DEFAULT_SETTINGS: Final = DetectionSettings()


@dataclass(frozen=True, slots=True)
class EpisodeAudio:
    """Fingerprints of one episode file; ``key`` identifies it (the version id)."""

    key: str
    duration_seconds: float
    intro: Fingerprint | None = None
    credits: Fingerprint | None = None


@dataclass(slots=True)
class _Found:
    segments: list[tuple[float, float]] = field(default_factory=list)
    comparisons: int = 0


async def fingerprint_episode(
    tools: MediaTools,
    key: str,
    path: Path,
    duration_seconds: float,
    *,
    audio_index: int = 0,
    time_limit: float = DEFAULT_TIME_LIMIT,
) -> EpisodeAudio:
    """Fingerprint the intro and credits windows of one episode (worker only).

    ``path`` must come from ``framehall.media.resolve_media_file``. A window
    that times out stays ``None``.
    """
    fingerprints: dict[Region, Fingerprint | None] = {"intro": None, "credits": None}
    windows: tuple[tuple[Region, tuple[float, float] | None], ...] = (
        ("intro", intro_window(duration_seconds)),
        ("credits", credits_window(duration_seconds)),
    )
    for region, window in windows:
        if window is not None:
            fingerprints[region] = await audio_fingerprint(
                tools,
                path,
                start=window[0],
                duration=window[1],
                audio_index=audio_index,
                time_limit=time_limit,
            )
    return EpisodeAudio(key, duration_seconds, fingerprints["intro"], fingerprints["credits"])


def _pairs(count: int, partners: int) -> Iterable[tuple[int, int]]:
    """Each episode with its next ``partners`` neighbours, every pair once."""
    for first in range(count):
        for second in range(first + 1, min(count, first + 1 + partners)):
            yield first, second


def _limits(region: Region, settings: DetectionSettings) -> tuple[float, float]:
    if region == "intro":
        return settings.min_intro_seconds, settings.max_intro_seconds
    return settings.min_credits_seconds, settings.max_credits_seconds


def _collect(
    episodes: Sequence[EpisodeAudio], region: Region, settings: DetectionSettings
) -> dict[str, _Found]:
    usable = [episode for episode in episodes if getattr(episode, region) is not None]
    found = {episode.key: _Found() for episode in usable}
    shortest, longest = _limits(region, settings)
    for first_index, second_index in _pairs(len(usable), settings.partners_per_episode):
        first, second = usable[first_index], usable[second_index]
        first_print: Fingerprint = getattr(first, region)
        second_print: Fingerprint = getattr(second, region)
        found[first.key].comparisons += 1
        found[second.key].comparisons += 1
        shared: SharedSegment | None = find_shared_segment(
            first_print, second_print, min_seconds=shortest
        )
        if shared is None or shared.duration_seconds > longest:
            continue  # nothing shared, or the same file twice
        found[first.key].segments.append((shared.first_start, shared.first_end))
        found[second.key].segments.append((shared.second_start, shared.second_end))
    return found


def _consensus(found: _Found) -> tuple[float, float, float] | None:
    """Median start and end of the largest group of agreeing segments, and the agreement."""
    if not found.segments or not found.comparisons:
        return None
    groups: list[list[tuple[float, float]]] = []
    for segment in sorted(found.segments):
        for group in groups:
            if (
                abs(group[0][0] - segment[0]) <= CLUSTER_TOLERANCE_SECONDS
                and abs(group[0][1] - segment[1]) <= CLUSTER_TOLERANCE_SECONDS * 2
            ):
                group.append(segment)
                break
        else:
            groups.append([segment])
    best = max(groups, key=lambda group: (len(group), statistics.median(e - s for s, e in group)))
    start = statistics.median(segment[0] for segment in best)
    end = statistics.median(segment[1] for segment in best)
    return start, end, min(1.0, len(best) / found.comparisons)


def detect_season(
    episodes: Sequence[EpisodeAudio], settings: DetectionSettings = DEFAULT_SETTINGS
) -> dict[str, tuple[Marker, ...]]:
    """Detected intro and credits markers per episode key (episodes in season order)."""
    markers: dict[str, list[Marker]] = {episode.key: [] for episode in episodes}
    durations = {episode.key: episode.duration_seconds for episode in episodes}
    regions: tuple[tuple[Region, MarkerKind], ...] = (
        ("intro", MarkerKind.INTRO),
        ("credits", MarkerKind.CREDITS),
    )
    for region, kind in regions:
        for key, found in _collect(episodes, region, settings).items():
            agreed = _consensus(found)
            if agreed is None:
                continue
            start, end, confidence = agreed
            if confidence < settings.min_agreement:
                continue
            start = min(start + FINGERPRINT_LEAD_SECONDS, end)
            if kind is MarkerKind.INTRO and start <= SNAP_SECONDS:
                start = 0.0
            if kind is MarkerKind.CREDITS and durations[key] - end <= SNAP_SECONDS:
                end = durations[key]
            end = min(end, durations[key])
            if end - start <= 0:
                continue
            markers[key].append(
                Marker(
                    kind=kind,
                    start_seconds=round(start, 2),
                    end_seconds=round(end, 2),
                    source=MarkerSource.FINGERPRINT,
                    confidence=round(confidence, 2),
                )
            )
    return {key: tuple(found) for key, found in markers.items()}


def combine_markers(*sources: Sequence[Marker]) -> tuple[Marker, ...]:
    """One marker per kind: the first source that has the kind wins (chapters first)."""
    chosen: dict[MarkerKind, Marker] = {}
    for markers in sources:
        for marker in markers:
            chosen.setdefault(marker.kind, marker)
    return tuple(sorted(chosen.values(), key=lambda marker: marker.start_seconds))
