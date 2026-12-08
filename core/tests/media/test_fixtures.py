"""Work package M1: the test media generator is complete, deterministic and cached."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from tests.fixtures.media import (
    CATALOG,
    FIXTURES,
    FixtureGenerationError,
    MediaFixture,
    MediaFixtureCache,
    generate,
    names_with_tag,
)
from tests.fixtures.media.generator import PseudoRandomBytes, by_name

FIXTURE_PACKAGE = Path(__file__).resolve().parents[1] / "fixtures" / "media"
MAX_FIXTURE_BYTES = 1024 * 1024


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_catalogue_names_and_files_are_unique() -> None:
    assert len(FIXTURES) == len(CATALOG)
    assert len({fixture.filename for fixture in CATALOG}) == len(CATALOG)
    with pytest.raises(ValueError, match="duplicate"):
        by_name([CATALOG[0], CATALOG[0]])


def test_catalogue_covers_the_required_formats() -> None:
    """The M1 list: containers, audio formats, subtitles, HDR and corrupt input."""
    suffixes = {Path(fixture.filename).suffix for fixture in CATALOG}
    required = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".mp3", ".flac", ".m4a", ".wav"}
    required |= {".opus", ".srt", ".vtt", ".ass"}
    assert required <= suffixes
    assert {"alac_m4a", "aac_m4a"} <= set(FIXTURES)
    assert names_with_tag("hdr")
    assert len(names_with_tag("corrupt")) >= 1
    assert set(names_with_tag("subtitle")) == {"srt", "vtt", "ass"}


def test_no_media_files_are_committed() -> None:
    committed = [path for path in FIXTURE_PACKAGE.rglob("*") if path.is_file()]
    assert committed
    assert all(path.suffix == ".py" for path in committed if "__pycache__" not in path.parts)


def test_every_fixture_is_generated(test_media: dict[str, Path]) -> None:
    assert set(test_media) == set(FIXTURES)
    for name, path in test_media.items():
        assert path.is_file(), name
        assert path.name == FIXTURES[name].filename
        assert 0 < path.stat().st_size <= MAX_FIXTURE_BYTES, name


def test_generation_is_deterministic(
    test_media: dict[str, Path], media_cache: MediaFixtureCache, tmp_path: Path
) -> None:
    """Regenerating every fixture with the same FFmpeg gives byte-identical files."""
    for fixture in CATALOG:
        fresh = generate(fixture, tmp_path / fixture.name, media_cache.ffmpeg)
        assert _sha256(fresh) == _sha256(test_media[fixture.name]), fixture.name


def test_cache_reuses_generated_files(media_cache: MediaFixtureCache, tmp_path: Path) -> None:
    cache = MediaFixtureCache(tmp_path / "cache", media_cache.ffmpeg)
    fixture = FIXTURES["srt"]
    first = cache.ensure(fixture)
    modified = first.stat().st_mtime_ns
    second = cache.ensure(fixture)
    assert first == second
    assert second.stat().st_mtime_ns == modified
    assert cache.generated == ["srt"]
    assert not list(first.parent.glob(".generate-*")), "temporary directories are removed"


def test_cache_key_follows_recipe_and_ffmpeg_version() -> None:
    fixture = FIXTURES["srt"]
    changed = replace(fixture, text="1\n00:00:00,000 --> 00:00:01,000\nChanged\n")
    assert fixture.cache_key("ffmpeg version 6.1") == fixture.cache_key("ffmpeg version 6.1")
    assert fixture.cache_key("ffmpeg version 6.1") != fixture.cache_key("ffmpeg version 7.1")
    assert fixture.cache_key("ffmpeg version 6.1") != changed.cache_key("ffmpeg version 6.1")


def test_failed_generation_raises_and_leaves_nothing(
    media_cache: MediaFixtureCache, tmp_path: Path
) -> None:
    broken = MediaFixture(
        name="broken",
        filename="broken.mp4",
        description="invalid FFmpeg arguments",
        commands=(("-f", "lavfi", "-i", "no_such_source", "{out}"),),
    )
    with pytest.raises(FixtureGenerationError, match="FFmpeg failed for broken"):
        generate(broken, tmp_path, media_cache.ffmpeg)
    assert list(tmp_path.iterdir()) == []


def test_fixture_without_output_is_an_error(tmp_path: Path) -> None:
    empty = MediaFixture(name="empty", filename="empty.bin", description="no recipe")
    with pytest.raises(FixtureGenerationError, match="produced no output"):
        generate(empty, tmp_path, "ffmpeg-is-not-needed")


def test_pseudo_random_bytes_are_stable(tmp_path: Path) -> None:
    spec = PseudoRandomBytes(size=1000, seed="seed", header=b"HEAD")
    fixture = MediaFixture(name="bytes", filename="b.bin", description="", random_bytes=spec)
    first = generate(fixture, tmp_path / "a", "unused")
    second = generate(fixture, tmp_path / "b", "unused")
    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes().startswith(b"HEAD")
    assert first.stat().st_size == 1000


def test_command_line_generates_selected_fixtures(
    media_cache: MediaFixtureCache, tmp_path: Path
) -> None:
    core = Path(__file__).resolve().parents[2]
    result = subprocess.run(  # noqa: S603 - fixed argument list
        [
            sys.executable,
            "-m",
            "tests.fixtures.media",
            str(tmp_path),
            "srt",
            "aac_m4a",
            "--ffmpeg",
            media_cache.ffmpeg,
        ],
        cwd=core,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in tmp_path.iterdir()) == ["subtitles.srt", "tone_aac.m4a"]


def test_command_line_rejects_unknown_fixture(tmp_path: Path) -> None:
    from tests.fixtures.media.__main__ import main

    assert main([str(tmp_path), "no_such_fixture", "--ffmpeg", "ffmpeg"]) == 2
