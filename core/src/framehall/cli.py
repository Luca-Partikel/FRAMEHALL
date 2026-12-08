"""Command line interface: ``framehall serve | migrate | check-config | setup-token``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from framehall import __version__
from framehall.config import Settings, get_settings
from framehall.logging import configure_logging


def _load_settings() -> Settings | None:
    try:
        return get_settings()
    except ValidationError as exc:
        print("Invalid FRAMEHALL configuration:", file=sys.stderr)
        for error in exc.errors():
            field = ".".join(str(part) for part in error["loc"]) or "settings"
            print(f"  {field}: {error['msg']}", file=sys.stderr)
        return None


def _serve(settings: Settings, host: str, port: int) -> int:
    import uvicorn

    configure_logging(settings)
    uvicorn.run(
        "framehall.app:create_app",
        factory=True,
        host=host,
        port=port,
        proxy_headers=bool(settings.trusted_proxies),
        forwarded_allow_ips=",".join(settings.trusted_proxies) or None,
        log_config=None,
        server_header=False,
    )
    return 0


def _migrate(settings: Settings) -> int:
    from framehall.db.migrations import upgrade

    configure_logging(settings)
    asyncio.run(upgrade(settings))
    return 0


def _setup_token(settings: Settings) -> int:
    from framehall.auth.setup import setup_required, setup_token_path, write_setup_token
    from framehall.db.session import create_engine, create_sessionmaker

    async def issue() -> str | None:
        engine = create_engine(settings)
        try:
            async with create_sessionmaker(engine)() as session:
                if not await setup_required(session):
                    return None
            return write_setup_token(settings)
        finally:
            await engine.dispose()

    token = asyncio.run(issue())
    if token is None:
        print("Setup is already complete; no setup token is needed.", file=sys.stderr)
        return 1
    print(token)
    print(f"Saved to {setup_token_path(settings)}", file=sys.stderr)
    return 0


def _check_config(settings: Settings) -> int:
    print(json.dumps(settings.redacted(), indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="framehall", description="FRAMEHALL Core")
    parser.add_argument("--version", action="version", version=f"framehall {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="0.0.0.0", help="bind address (default: 0.0.0.0)")  # noqa: S104 - server inside a container
    serve.add_argument("--port", type=int, default=8080, help="port (default: 8080)")

    sub.add_parser("migrate", help="apply database migrations up to the latest revision")
    sub.add_parser("check-config", help="print the effective settings with secrets masked")
    sub.add_parser(
        "setup-token",
        help="issue a new first-run setup token (only while no SUPERADMIN exists)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = _load_settings()
    if settings is None:
        return 2
    if args.command == "serve":
        return _serve(settings, args.host, args.port)
    if args.command == "migrate":
        return _migrate(settings)
    if args.command == "setup-token":
        return _setup_token(settings)
    return _check_config(settings)
