"""Fixtures for marker tests that run FFmpeg.

Without FFmpeg those tests are skipped; ``FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS=1``
(as in CI) makes a missing tool, or an FFmpeg without the chromaprint muxer, a
failure instead.
"""

from __future__ import annotations

import os
import subprocess
from typing import NoReturn

import pytest

from framehall.media import MediaToolNotFoundError, MediaTools

REQUIRE_TOOLS_ENV = "FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS"


def _unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_TOOLS_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRE_TOOLS_ENV}=1)")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def chromaprint_tools() -> MediaTools:
    """FFmpeg from PATH, built with the chromaprint muxer."""
    try:
        tools = MediaTools.discover()
    except MediaToolNotFoundError as exc:
        _unavailable(f"FFmpeg/FFprobe not available: {exc}")
    muxers = subprocess.run(  # noqa: S603 - fixed arguments, resolved executable
        [tools.ffmpeg, "-hide_banner", "-muxers"],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    ).stdout
    if not any(line.split()[1:2] == ["chromaprint"] for line in muxers.splitlines()):
        _unavailable("FFmpeg has no chromaprint muxer")
    return tools
