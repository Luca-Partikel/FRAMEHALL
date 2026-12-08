"""Generate test media with FFmpeg and keep it in a content-addressed cache.

Every fixture is described by a :class:`MediaFixture` (FFmpeg argument lists,
auxiliary text or binary inputs and optional post-processing). Its cache key is a hash
of that description, :data:`GENERATOR_VERSION` and the FFmpeg version, so a
changed recipe or another FFmpeg build produces a new file instead of reusing
a stale one. Files are written to a temporary directory and moved into place
atomically; an interrupted run never leaves a half-written fixture behind.

Nothing generated here is committed to the repository.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

# Bump to regenerate every cached fixture after a change to this module.
GENERATOR_VERSION = 1
FFMPEG_TIMEOUT_SECONDS = 120


class FixtureGenerationError(RuntimeError):
    """FFmpeg failed or produced no output for a fixture."""


@dataclass(frozen=True, slots=True)
class TextInput:
    """An auxiliary file (subtitles, chapter metadata) written before FFmpeg runs."""

    name: str
    content: str


@dataclass(frozen=True, slots=True)
class BinaryInput:
    """An auxiliary binary file (for example PGS subtitles) written before FFmpeg runs."""

    name: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Truncate:
    """Keep only the first ``keep_bytes`` bytes of an intermediate file."""

    source: str
    keep_bytes: int


@dataclass(frozen=True, slots=True)
class PseudoRandomBytes:
    """Deterministic bytes from a SHA-256 chain, optionally after a magic header."""

    size: int
    seed: str
    header: bytes = b""


@dataclass(frozen=True, slots=True)
class MediaFixture:
    """Recipe for one test file.

    ``commands`` are FFmpeg argument lists without the executable and the
    common flags (``-nostdin -hide_banner -loglevel error -y``). In arguments,
    ``{work}`` is the working directory and ``{out}`` the output file.
    """

    name: str
    filename: str
    description: str
    commands: tuple[tuple[str, ...], ...] = ()
    inputs: tuple[TextInput | BinaryInput, ...] = ()
    text: str | None = None
    truncate: Truncate | None = None
    random_bytes: PseudoRandomBytes | None = None
    tags: frozenset[str] = field(default_factory=frozenset)

    def cache_key(self, ffmpeg_version: str) -> str:
        recipe = repr((GENERATOR_VERSION, ffmpeg_version, self))
        return hashlib.sha256(recipe.encode("utf-8")).hexdigest()[:20]


def ffmpeg_version(ffmpeg: str) -> str:
    """First line of ``ffmpeg -version``, used in every cache key."""
    result = subprocess.run(  # noqa: S603 - fixed argument list
        [ffmpeg, "-hide_banner", "-version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout.splitlines()[0].strip()


def generate(fixture: MediaFixture, destination: Path, ffmpeg: str) -> Path:
    """Create ``fixture`` as ``destination / fixture.filename`` and return that path."""
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / fixture.filename
    with tempfile.TemporaryDirectory(prefix=".generate-", dir=destination) as work_dir:
        work = Path(work_dir)
        output = work / fixture.filename
        for item in fixture.inputs:
            if isinstance(item, BinaryInput):
                (work / item.name).write_bytes(item.data)
            else:
                (work / item.name).write_text(item.content, encoding="utf-8")
        for command in fixture.commands:
            _run_ffmpeg(ffmpeg, [_expand(arg, work, output) for arg in command], fixture)
        if fixture.text is not None:
            output.write_text(fixture.text, encoding="utf-8")
        if fixture.truncate is not None:
            data = (work / fixture.truncate.source).read_bytes()
            output.write_bytes(data[: fixture.truncate.keep_bytes])
        if fixture.random_bytes is not None:
            output.write_bytes(_pseudo_random(fixture.random_bytes))
        if not output.is_file() or output.stat().st_size == 0:
            msg = f"fixture {fixture.name} produced no output"
            raise FixtureGenerationError(msg)
        os.replace(output, target)
    return target


class MediaFixtureCache:
    """Generated fixtures under ``root/<cache key>/<filename>``."""

    def __init__(self, root: Path, ffmpeg: str) -> None:
        self.root = root
        self.ffmpeg = ffmpeg
        self.ffmpeg_version = ffmpeg_version(ffmpeg)
        self.generated: list[str] = []

    def path_for(self, fixture: MediaFixture) -> Path:
        return self.root / fixture.cache_key(self.ffmpeg_version) / fixture.filename

    def ensure(self, fixture: MediaFixture) -> Path:
        """Path of the fixture, generating it only when it is not cached yet."""
        path = self.path_for(fixture)
        if path.is_file():
            return path
        generate(fixture, path.parent, self.ffmpeg)
        self.generated.append(fixture.name)
        return path

    def ensure_all(self, fixtures: Iterable[MediaFixture]) -> dict[str, Path]:
        return {fixture.name: self.ensure(fixture) for fixture in fixtures}


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _expand(argument: str, work: Path, output: Path) -> str:
    return argument.replace("{out}", str(output)).replace("{work}", str(work))


def _run_ffmpeg(ffmpeg: str, arguments: list[str], fixture: MediaFixture) -> None:
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *arguments]
    try:
        result = subprocess.run(  # noqa: S603 - argument list from the fixture catalogue
            command,
            capture_output=True,
            text=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        msg = f"FFmpeg timed out while generating {fixture.name}"
        raise FixtureGenerationError(msg) from exc
    if result.returncode != 0:
        msg = (
            f"FFmpeg failed for {fixture.name} (exit {result.returncode}): {result.stderr[-2000:]}"
        )
        raise FixtureGenerationError(msg)


def _pseudo_random(spec: PseudoRandomBytes) -> bytes:
    blocks: list[bytes] = []
    state = spec.seed.encode("utf-8")
    while len(blocks) * hashlib.sha256().digest_size < spec.size:
        state = hashlib.sha256(state).digest()
        blocks.append(state)
    return (spec.header + b"".join(blocks))[: max(spec.size, len(spec.header))]


def by_name(fixtures: Iterable[MediaFixture]) -> Mapping[str, MediaFixture]:
    result: dict[str, MediaFixture] = {}
    for fixture in fixtures:
        if fixture.name in result:
            msg = f"duplicate fixture name: {fixture.name}"
            raise ValueError(msg)
        result[fixture.name] = fixture
    return result
