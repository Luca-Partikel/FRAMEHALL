"""Generate the test media into a directory: ``python -m tests.fixtures.media DIR [NAME ...]``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tests.fixtures.media.catalog import CATALOG, FIXTURES
from tests.fixtures.media.generator import FixtureGenerationError, find_ffmpeg, generate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate FRAMEHALL test media with FFmpeg.")
    parser.add_argument("directory", type=Path, help="output directory")
    parser.add_argument("names", nargs="*", help=f"fixtures to generate: {', '.join(FIXTURES)}")
    parser.add_argument("--ffmpeg", default=None, help="FFmpeg executable (default: from PATH)")
    args = parser.parse_args(argv)

    ffmpeg = args.ffmpeg or find_ffmpeg()
    if ffmpeg is None:
        print("ffmpeg was not found on PATH; pass --ffmpeg", file=sys.stderr)
        return 2
    unknown = [name for name in args.names if name not in FIXTURES]
    if unknown:
        print(f"unknown fixtures: {', '.join(unknown)}", file=sys.stderr)
        return 2

    selected = [FIXTURES[name] for name in args.names] if args.names else list(CATALOG)
    try:
        for fixture in selected:
            path = generate(fixture, args.directory, ffmpeg)
            print(f"{path}  ({path.stat().st_size} bytes)  {fixture.description}")
    except FixtureGenerationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
