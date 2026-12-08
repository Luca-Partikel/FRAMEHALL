"""Detection on real encoded audio: three generated episodes share a theme
(at different times) and end credits, with different noise around them."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from framehall.markers import MarkerKind, detect_season, fingerprint_episode
from framehall.media import MediaTools

DURATION = 160.0
THEME_SECONDS = 20.0
CREDITS_SECONDS = 20.0
THEME = (
    "0.25*sin(2*PI*(330+110*floor(mod(t*2\\,6)))*t)+0.2*sin(2*PI*(495+55*floor(mod(t*3\\,7)))*t)"
)
CREDITS = (
    "0.25*sin(2*PI*(262+131*floor(mod(t*1.5\\,5)))*t)"
    "+0.15*sin(2*PI*(784-98*floor(mod(t*2.5\\,4)))*t)"
)
EPISODES = {"e1": (2.0, 11), "e2": (6.0, 21), "e3": (10.0, 31)}  # intro start, noise seed


def _make_episode(tools: MediaTools, target: Path, intro_at: float, seed: int) -> None:
    middle = DURATION - intro_at - THEME_SECONDS - CREDITS_SECONDS
    graph = ";".join(
        (
            f"anoisesrc=d={intro_at}:c=pink:seed={seed}:a=0.3:r=22050[a]",
            f"aevalsrc=exprs={THEME}:d={THEME_SECONDS}:s=22050[theme]",
            f"anoisesrc=d={middle}:c=pink:seed={seed + 1}:a=0.3:r=22050[b]",
            f"aevalsrc=exprs={CREDITS}:d={CREDITS_SECONDS}:s=22050[credits]",
            "[a][theme][b][credits]concat=n=4:v=0:a=1[out]",
        )
    )
    subprocess.run(  # noqa: S603 - fixed arguments, resolved executable
        [
            tools.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-ac",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            str(target),
        ],
        check=True,
        timeout=120,
    )


@pytest.fixture(scope="module")
def season(
    chromaprint_tools: MediaTools, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("season")
    files = {}
    for key, (intro_at, seed) in EPISODES.items():
        files[key] = folder / f"{key}.mka"
        _make_episode(chromaprint_tools, files[key], intro_at, seed)
    return files


async def test_detects_intro_and_credits(
    chromaprint_tools: MediaTools, season: dict[str, Path]
) -> None:
    episodes = [
        await fingerprint_episode(chromaprint_tools, key, path, DURATION, time_limit=60)
        for key, path in season.items()
    ]
    for episode in episodes:
        assert episode.intro is not None
        assert episode.credits is not None
    found = detect_season(episodes)
    for key, (intro_at, _seed) in EPISODES.items():
        intro = next(marker for marker in found[key] if marker.kind is MarkerKind.INTRO)
        credits = next(marker for marker in found[key] if marker.kind is MarkerKind.CREDITS)
        expected_start = 0.0 if intro_at <= 3 else intro_at
        assert intro.start_seconds == pytest.approx(expected_start, abs=1.0)
        assert intro.end_seconds == pytest.approx(intro_at + THEME_SECONDS, abs=1.5)
        assert credits.start_seconds == pytest.approx(DURATION - CREDITS_SECONDS, abs=1.0)
        assert credits.end_seconds == DURATION
