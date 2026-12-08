"""Command line interface.

``framehall-installer`` (or ``framehall-installer install``) starts the
interactive installer, which installs FRAMEHALL after a review of the plan.
``install --yes`` installs without the interactive screens, ``install
--resume`` continues an interrupted installation, and ``install --preview``
walks through the plan without changing anything. ``framehall-installer
detect`` prints the system report and only reads the system.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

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
from framehall_installer.detect.storage import PathSpace, space_for_path
from framehall_installer.manage import cli as manage_cli
from framehall_installer.plan.executor import DeployRunner
from framehall_installer.plan.ownership import bundle_hint, bundle_problems, data_root_problems
from framehall_installer.plan.project import BundleError, check_bundle
from framehall_installer.plan.runner import PreviewRunner, Runner
from framehall_installer.plan.settings import (
    DEFAULT_FRONTEND_SUBNET,
    DEFAULT_GATEWAY_SUBNET,
    DEVELOPMENT_CORE_IMAGE,
    AccessMode,
    InstallMode,
    TlsIssuer,
    default_settings,
    metadata_country,
    metadata_language,
    metadata_locale,
    private_subnet,
)
from framehall_installer.plan.state import InstallStatus, StateError, load_state
from framehall_installer.plan.tmdb import TmdbKeyError, read_tmdb_key_file
from framehall_installer.unattended import run_unattended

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
        help="install FRAMEHALL (default): interactive, or unattended with --yes",
    )
    install.add_argument(
        "--preview",
        action="store_true",
        help="walk through the plan without changing anything (no root needed)",
    )
    install.add_argument(
        "--yes",
        action="store_true",
        help="install without the interactive screens, with the settings below",
    )
    install.add_argument(
        "--resume",
        action="store_true",
        help="continue an interrupted installation with its saved settings (unattended)",
    )
    install.add_argument(
        "--deploy-dir",
        metavar="DIR",
        help="deployment bundle with the Compose files (default: deploy/ of this checkout)",
    )
    install.add_argument(
        "--replay",
        type=Path,
        metavar="FILE",
        help="use a recording from 'detect --record' instead of this system (preview only)",
    )
    install.add_argument(
        "--reuse-data",
        action="store_true",
        help="with --yes: continue with the data an uninstall kept in the data directory",
    )
    install.add_argument(
        "--show-setup-token",
        action="store_true",
        help="with --yes or --resume: print Core's one-time setup token instead of its file "
        "(output that lands in logs would keep it)",
    )
    install.add_argument(
        "--image",
        default=DEVELOPMENT_CORE_IMAGE,
        help=f"FRAMEHALL Core image to install (default: {DEVELOPMENT_CORE_IMAGE})",
    )
    options = install.add_argument_group(
        "settings for --yes", "Unset options keep the defaults the interactive installer proposes."
    )
    options.add_argument("--data-root", metavar="DIR", help=f"default: {DEFAULT_DATA_ROOT}")
    options.add_argument("--media-root", metavar="DIR", help="existing media directory, read-only")
    options.add_argument("--access", choices=[mode.value for mode in AccessMode])
    options.add_argument(
        "--site-address",
        action="append",
        metavar="NAME",
        help="name or address clients use (repeatable; default: host name and LAN addresses)",
    )
    options.add_argument("--tls-issuer", choices=[issuer.value for issuer in TlsIssuer])
    options.add_argument("--tls-default-name", metavar="NAME")
    options.add_argument("--http-port", type=int, metavar="PORT")
    options.add_argument("--https-port", type=int, metavar="PORT")
    options.add_argument("--core-bind", metavar="ADDRESS")
    options.add_argument("--core-port", type=int, metavar="PORT")
    options.add_argument("--trusted-proxy", action="append", metavar="CIDR")
    options.add_argument("--allow-plain-http", action="store_true", default=None)
    options.add_argument("--server-name", metavar="NAME")
    options.add_argument(
        "--metadata-language",
        type=_metadata_language,
        metavar="LANG",
        help="language of titles and overviews, such as de or de-DE (default: from the locale)",
    )
    options.add_argument(
        "--tmdb-key-file",
        metavar="FILE",
        help="file with the TMDB API read access token or API key to store (never shown); "
        "also with --resume",
    )
    options.add_argument(
        "--metadata-country",
        type=_metadata_country,
        metavar="CC",
        help="country whose age ratings apply, such as DE (default: from the locale)",
    )
    options.add_argument(
        "--frontend-subnet",
        type=_private_subnet,
        metavar="CIDR",
        help="private network between Caddy and Core, if the default "
        f"{DEFAULT_FRONTEND_SUBNET} is in use here",
    )
    options.add_argument(
        "--gateway-subnet",
        type=_private_subnet,
        metavar="CIDR",
        help="private network between the downloader and its egress gateway, if the "
        f"default {DEFAULT_GATEWAY_SUBNET} is in use here",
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
    manage_cli.add_parsers(sub)
    return parser


def _metadata_language(text: str) -> str:
    try:
        return metadata_language(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _metadata_country(text: str) -> str:
    try:
        return metadata_country(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _private_subnet(text: str) -> str:
    try:
        return private_subnet(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _load_replay(path: Path) -> ReplayHost | None:
    try:
        return ReplayHost.load(path)
    except (OSError, json.JSONDecodeError, RecordingFormatError) as exc:
        print(f"cannot read recording {path}: {exc}", file=sys.stderr)
        return None


# Options that change the settings; --resume uses the saved settings instead.
SETTING_OPTIONS = {
    "data_root": "data_root",
    "media_root": "media_root",
    "access": "access",
    "site_address": "site_addresses",
    "tls_issuer": "tls_issuer",
    "tls_default_name": "tls_default_name",
    "http_port": "http_port",
    "https_port": "https_port",
    "core_bind": "core_bind",
    "core_port": "core_port",
    "trusted_proxy": "trusted_proxies",
    "allow_plain_http": "allow_plain_http",
    "server_name": "server_name",
    "metadata_language": "metadata_language",
    "metadata_country": "metadata_country",
    "frontend_subnet": "frontend_subnet",
    "gateway_subnet": "gateway_subnet",
}


def _setting_overrides(args: argparse.Namespace) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for option, field in SETTING_OPTIONS.items():
        value = getattr(args, option)
        if value is None:
            continue
        if option == "access":
            value = AccessMode(value)
        elif option == "tls_issuer":
            value = TlsIssuer(value)
        elif isinstance(value, list):
            value = tuple(value)
        overrides[field] = value
    return overrides


def default_bundle() -> str | None:
    """deploy/ of the source checkout this installer runs from, if any."""
    candidate = Path(__file__).resolve().parents[3] / "deploy"
    return str(candidate) if (candidate / "compose.yaml").is_file() else None


def _fail(message: str) -> int:
    print(f"framehall-installer: {message}", file=sys.stderr)
    return 1


def _install(args: argparse.Namespace) -> int:
    overrides = _setting_overrides(args)
    unattended = args.yes or args.resume
    preview = args.preview or args.replay is not None
    if args.resume and overrides:
        return _fail("--resume uses the saved settings; leave out the setting options")
    if overrides and not unattended:
        return _fail("setting options need --yes (the interactive installer asks for them)")
    if args.resume and preview:
        return _fail("--resume continues a real installation; it cannot be a preview")
    if args.reuse_data and not args.yes:
        return _fail("--reuse-data is for --yes")
    if args.show_setup_token and not unattended:
        return _fail("--show-setup-token is for --yes and --resume (the screen shows the token)")
    if args.tmdb_key_file and not unattended:
        return _fail("--tmdb-key-file is for --yes and --resume (the interactive installer asks)")
    tmdb_key = None
    if args.tmdb_key_file:
        try:
            tmdb_key = read_tmdb_key_file(args.tmdb_key_file)
        except (OSError, TmdbKeyError) as exc:
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
            return _fail(f"--tmdb-key-file {args.tmdb_key_file}: {reason}")
    if not preview and os.geteuid() != 0:
        return _fail("installing needs root: run it with sudo, or look around with --preview")

    state = None
    if not preview:
        try:
            state = load_state()
        except StateError as exc:
            return _fail(str(exc))
        if state is not None and state.status is InstallStatus.COMPLETE:
            state = None
    if args.resume and state is None:
        return _fail("there is no interrupted installation to continue")

    bundle = None
    if not preview:
        bundle = args.deploy_dir or default_bundle()
        if bundle is None:
            return _fail("pass --deploy-dir with the deployment bundle (the Compose files)")
        try:
            check_bundle(bundle)
        except BundleError as exc:
            return _fail(str(exc))
        unsafe = bundle_problems(bundle)
        if unsafe:
            details = " ".join(problem.message for problem in unsafe)
            return _fail(
                f"the deployment bundle {bundle} could be changed by another user, and the "
                f"installer runs its files as root: {details} {bundle_hint(bundle)}"
            )

    host: Host
    if args.replay is not None:
        replay = _load_replay(args.replay)
        if replay is None:
            return 1
        host = replay
    else:
        host = LocalHost()
    data_root = (
        state.settings.data_root
        if state is not None and (args.resume or not unattended)
        else args.data_root or DEFAULT_DATA_ROOT
    )
    ports = {
        *DEFAULT_PORTS,
        *(port for port in (args.http_port, args.https_port, args.core_port) if port),
    }
    print("Checking this system (read-only) ...", file=sys.stderr)
    report = collect_system_report(host, data_root=data_root, ports=sorted(ports))

    def measure(path: str) -> PathSpace | None:
        return space_for_path(host, path, report.mounts)

    # Ownership on this machine; a replay describes another one.
    ownership = None if args.replay is not None else data_root_problems

    runner: Runner
    if preview or bundle is None:
        runner = PreviewRunner(step_delay=0.0 if unattended else 0.4)
    else:
        runner = DeployRunner(report=report, bundle=bundle)

    if unattended:
        if args.resume and state is not None:
            settings = state.settings
        else:
            settings = replace(
                default_settings(report, InstallMode.ADVANCED, locale=metadata_locale(os.environ)),
                core_image=args.image,
                **overrides,
            )
        return run_unattended(
            report=report,
            settings=settings,
            measure=measure,
            runner=runner,
            resuming=args.resume,
            reuse_data=args.reuse_data,
            ownership=ownership,
            show_setup_token=args.show_setup_token,
            tmdb_key=tmdb_key,
        )

    # Textual loads only for the interactive installer.
    try:
        from framehall_installer.tui.app import InstallerApp
    except ImportError as exc:
        return _fail(
            f"the interactive installer needs Textual ({exc}); use the release file "
            "framehall-installer-<version>.pyz, which contains it, or install with --yes"
        )
    app = InstallerApp(
        report=report,
        measure=measure,
        runner=runner,
        core_image=args.image,
        resume=state,
        ownership=ownership,
        locale=metadata_locale(os.environ),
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
    if args.command in manage_cli.COMMANDS:
        return manage_cli.COMMANDS[args.command](args, default_bundle)
    return 2
