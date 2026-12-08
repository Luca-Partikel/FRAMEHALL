"""Record a container image as a detection fixture (development tool, not shipped).

Starts a throwaway container from IMAGE, optionally installs Debian packages
into it and gives it access to the host's Docker daemon, then runs the normal
detection through ``docker exec`` and saves the recording::

    python3 tests/tools/record_container.py debian:13 tests/fixtures/systems/debian-13.json \\
        --deb /path/to/docker-ce-cli.deb --deb /path/to/docker-compose-plugin.deb \\
        --docker-socket

Only the container is changed; it is removed afterwards. Requires Docker.
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from framehall_installer.detect import RecordingHost, collect_system_report
from framehall_installer.detect.host import CommandResult, DiskUsage

_ENV = ("-e", "LC_ALL=C.UTF-8", "-e", "LANG=C.UTF-8")


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, errors="replace", check=False
    )


class DockerExecHost:
    """A :class:`~framehall_installer.detect.host.Host` inside a running container."""

    def __init__(self, container: str) -> None:
        self._container = container

    def _exec(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return _docker("exec", *_ENV, self._container, *argv)

    def read_text(self, path: str) -> str | None:
        result = self._exec("cat", "--", path)
        return result.stdout if result.returncode == 0 else None

    def list_dir(self, path: str) -> list[str] | None:
        result = self._exec("sh", "-c", '[ -d "$1" ] && ls -1A -- "$1"', "sh", path)
        if result.returncode != 0:
            return None
        return sorted(line for line in result.stdout.splitlines() if line)

    def read_link(self, path: str) -> str | None:
        result = self._exec("readlink", "--", path)
        return result.stdout.strip() if result.returncode == 0 else None

    def exists(self, path: str) -> bool:
        return self._exec("sh", "-c", '[ -e "$1" ] || [ -L "$1" ]', "sh", path).returncode == 0

    def run(self, argv: Sequence[str]) -> CommandResult | None:
        if self._exec("sh", "-c", 'command -v "$1"', "sh", argv[0]).returncode != 0:
            return None
        result = self._exec(*argv)
        return CommandResult(result.returncode, result.stdout, result.stderr)

    def disk_usage(self, path: str) -> DiskUsage | None:
        result = self._exec("stat", "--file-system", "--format", "%S %b %f %a", "--", path)
        if result.returncode != 0:
            return None
        size, blocks, free, available = (int(value) for value in result.stdout.split())
        return DiskUsage(size * blocks, size * (blocks - free), size * available)

    def effective_uid(self) -> int:
        return int(self._exec("id", "-u").stdout.strip())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("image")
    parser.add_argument("output", type=Path)
    parser.add_argument("--deb", type=Path, action="append", default=[], help="package to install")
    parser.add_argument(
        "--docker-socket", action="store_true", help="mount /var/run/docker.sock into the container"
    )
    parser.add_argument("--note", default="", help="extra text for the recording description")
    args = parser.parse_args(argv)

    run_args = ["run", "--detach", "--rm"]
    if args.docker_socket:
        run_args += ["--volume", "/var/run/docker.sock:/var/run/docker.sock"]
    for index, deb in enumerate(args.deb):
        run_args += ["--volume", f"{deb.resolve()}:/fixture-{index}.deb:ro"]
    started = _docker(*run_args, args.image, "sleep", "infinity")
    if started.returncode != 0:
        print(started.stderr, file=sys.stderr)
        return 1
    container = started.stdout.strip()
    try:
        if args.deb:
            debs = [f"/fixture-{index}.deb" for index in range(len(args.deb))]
            installed = _docker("exec", container, "dpkg", "--install", *debs)
            if installed.returncode != 0:
                print(installed.stdout, installed.stderr, file=sys.stderr)
                return 1
        digest = _docker("image", "inspect", "--format", "{{index .RepoDigests 0}}", args.image)
        recorder = RecordingHost(DockerExecHost(container))
        collect_system_report(recorder)
        packages = ", ".join(deb.name for deb in args.deb) or "none"
        description = (
            f"Container of {digest.stdout.strip() or args.image}, recorded "
            f"{datetime.date.today().isoformat()} with tests/tools/record_container.py "
            f"(added packages: {packages}; Docker socket: "
            f"{'host daemon' if args.docker_socket else 'none'}). {args.note}"
        ).strip()
        recorder.save(args.output, description)
    finally:
        _docker("rm", "--force", container)
    print(f"recorded {args.image} to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
