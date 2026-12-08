"""Command line interface.

``framehall-installer`` (or ``framehall-installer install``) starts the
interactive installer; ``framehall-installer detect`` prints the system
report. Both only read the system in this version.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from framehall_installer import __version__
from framehall_installer.detect import (
    LocalHost,
    RecordingHost,
    ReplayHost,
    collect_system_report,
    format_report,
    to_jsonable,
)
from framehall_installer.detect.host import Host, RecordingFormatError
from framehall_installer.detect.installation import DEFAULT_DATA_ROOT
from framehall_installer.detect.ports import DEFAULT_PORTS
from framehall_installer.detect.storage import space_for_path
from framehall_installer.plan.settings import DEVELOPMENT_CORE_IMAGE

RECORDING_NOTICE = (
    "The recording contains the host name, network addresses, disk models and "
    "the installed software of this machine. Review it before you share it."
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="framehall-installer", description="FRAMEHALL Installer")
    parser.add_argument("--version", action="version", version=f"framehall-installer {__version__}")
    sub = parser.add_subparsers(dest="command")

    install = sub.add_parser(
        "install",
        help="start the interactive installer (default; this version only previews the plan)",
    )
    install.add_argument(
        "--replay",
        type=Path,
        metavar="FILE",
        help="use a recording from 'detect --record' instead of this system",
    )
    install.add_argument(
        "--image",
        default=DEVELOPMENT_CORE_IMAGE,
        help=f"FRAMEHALL Core image to install (default: {DEVELOPMENT_CORE_IMAGE})",
    )

    detect = sub.add_parser(
        "detect", help="inspect this system (read-only) and print what the installer would use"
    )
    detect.add_argument("--json", action="store_true", help="print the full report as JSON")
    detect.add_argument(
        "--data-root",
        default=DEFAULT_DATA_ROOT,
        help=f"planned data directory (default: {DEFAULT_DATA_ROOT})",
    )
    detect.add_argument(
        "--port",
        type=int,
        action="append",
        dest="ports",
        metavar="PORT",
        help="port that must be free (repeatable; default: 80, 443, 8080)",
    )
    source = detect.add_mutually_exclusive_group()
    source.add_argument(
        "--record",
        type=Path,
        metavar="FILE",
        help="also save everything read from the system to FILE (for bug reports and tests)",
    )
    source.add_argument(
        "--replay", type=Path, metavar="FILE", help="read a recording instead of this system"
    )
    return parser


def _load_replay(path: Path) -> ReplayHost | None:
    try:
        return ReplayHost.load(path)
    except (OSError, json.JSONDecodeError, RecordingFormatError) as exc:
        print(f"cannot read recording {path}: {exc}", file=sys.stderr)
        return None


def _install(args: argparse.Namespace) -> int:
    host: Host
    if args.replay is not None:
        replay = _load_replay(args.replay)
        if replay is None:
            return 1
        host = replay
    else:
        host = LocalHost()
    print("Checking this system (read-only) ...", file=sys.stderr)
    report = collect_system_report(host)

    # Textual loads only for the interactive installer.
    try:
        from framehall_installer.tui.app import InstallerApp
    except ImportError as exc:
        print(
            f"the interactive installer needs Textual ({exc}); use the release file "
            "framehall-installer-<version>.pyz, which contains it",
            file=sys.stderr,
        )
        return 1
    from framehall_installer.plan.runner import PreviewRunner

    app = InstallerApp(
        report=report,
        measure=lambda path: space_for_path(host, path, report.mounts),
        runner=PreviewRunner(step_delay=0.4),
        core_image=args.image,
    )
    app.run()
    return app.return_code or 0


def _detect(args: argparse.Namespace) -> int:
    host: Host
    recorder: RecordingHost | None = None
    if args.replay is not None:
        replay = _load_replay(args.replay)
        if replay is None:
            return 1
        host = replay
    elif args.record is not None:
        host = recorder = RecordingHost(LocalHost())
    else:
        host = LocalHost()

    ports = tuple(args.ports) if args.ports else DEFAULT_PORTS
    if any(not 0 < port < 65536 for port in ports):
        print("ports must be between 1 and 65535", file=sys.stderr)
        return 2
    report = collect_system_report(host, data_root=args.data_root, ports=ports)

    if args.json:
        print(json.dumps(to_jsonable(report), indent=2, ensure_ascii=False))
    else:
        print(format_report(report))

    if recorder is not None:
        try:
            recorder.save(args.record, description="framehall-installer detect --record")
        except OSError as exc:
            print(f"cannot write recording {args.record}: {exc}", file=sys.stderr)
            return 1
        print(f"\nRecording saved to {args.record}. {RECORDING_NOTICE}", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or (
        arguments[0].startswith("-") and arguments[0] not in ("-h", "--help", "--version")
    ):
        arguments.insert(0, "install")
    args = parser.parse_args(arguments)
    if args.command == "detect":
        return _detect(args)
    if args.command == "install":
        return _install(args)
    return 2
