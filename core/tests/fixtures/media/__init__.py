"""Test media generated with FFmpeg at test time (work package M1).

Use the ``test_media`` pytest fixture from ``tests/media/conftest.py``; to
inspect the files by hand, generate them into a directory::

    uv run python -m tests.fixtures.media /tmp/framehall-media
"""

from tests.fixtures.media.catalog import CATALOG, FIXTURES, IRREGULAR_KEYFRAMES, names_with_tag
from tests.fixtures.media.generator import (
    FixtureGenerationError,
    MediaFixture,
    MediaFixtureCache,
    find_ffmpeg,
    generate,
)

__all__ = [
    "CATALOG",
    "FIXTURES",
    "IRREGULAR_KEYFRAMES",
    "FixtureGenerationError",
    "MediaFixture",
    "MediaFixtureCache",
    "find_ffmpeg",
    "generate",
    "names_with_tag",
]
