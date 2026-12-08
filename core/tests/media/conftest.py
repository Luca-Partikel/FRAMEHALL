"""Fixtures for media engine tests.

Tests that need FFmpeg and FFprobe use the ``media_tools`` or ``test_media``
fixtures. Without the tools they are skipped; set
``FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS=1`` (as CI does) to make a missing tool
a failure instead. Generated media is cached under ``.pytest_cache`` or in
``FRAMEHALL_TEST_MEDIA_DIR`` when that is set.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NoReturn

import pytest

from framehall.media import MediaToolNotFoundError, MediaTools
from tests.fixtures.media import CATALOG, MediaFixtureCache

REQUIRE_TOOLS_ENV = "FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS"
MEDIA_DIR_ENV = "FRAMEHALL_TEST_MEDIA_DIR"


def _tools_unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_TOOLS_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRE_TOOLS_ENV}=1)")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def media_tools() -> MediaTools:
    """FFmpeg and FFprobe from PATH."""
    try:
        return MediaTools.discover()
    except MediaToolNotFoundError as exc:
        _tools_unavailable(f"FFmpeg/FFprobe not available: {exc}")


@pytest.fixture(scope="session")
def media_cache(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    media_tools: MediaTools,
) -> MediaFixtureCache:
    configured = os.environ.get(MEDIA_DIR_ENV)
    if configured:
        root = Path(configured)
    elif getattr(request.config, "cache", None) is not None:
        root = request.config.cache.mkdir("framehall-test-media")
    else:
        root = tmp_path_factory.mktemp("framehall-test-media")
    root.mkdir(parents=True, exist_ok=True)
    return MediaFixtureCache(root.resolve(), media_tools.ffmpeg)


@pytest.fixture(scope="session")
def test_media(media_cache: MediaFixtureCache) -> dict[str, Path]:
    """Every catalogue file, generated on first use and cached afterwards."""
    return media_cache.ensure_all(CATALOG)


@pytest.fixture(scope="session")
def media_root(media_cache: MediaFixtureCache, test_media: dict[str, Path]) -> Path:
    """Library root that contains every generated file."""
    return media_cache.root
