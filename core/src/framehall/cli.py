"""Command line interface.

``framehall serve | worker | migrate | check-config | setup-token |
users reset-password | openapi``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import structlog
from pydantic import ValidationError

from framehall import __version__
from framehall.config import QUEUE_CONCURRENCY, Settings, get_settings, parse_worker_queues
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
    from framehall.events.router import WS_MAX_MESSAGE_BYTES

    uvicorn.run(
        "framehall.app:create_app",
        factory=True,
        host=host,
        port=port,
        ws_max_size=WS_MAX_MESSAGE_BYTES,
        proxy_headers=bool(settings.trusted_proxies),
        forwarded_allow_ips=",".join(settings.trusted_proxies) or None,
        log_config=None,
        server_header=False,
    )
    return 0


def _migrate(settings: Settings) -> int:
    from framehall.db.migrations import apply_role_logins, check_role_privileges, upgrade

    configure_logging(settings)
    asyncio.run(upgrade(settings))
    for role in asyncio.run(apply_role_logins(settings)):
        structlog.get_logger(__name__).info("database_role_login_set", role=role)
    asyncio.run(check_role_privileges(settings))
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


def _reset_password(settings: Settings, username: str, *, enable: bool) -> int:
    from redis.asyncio import Redis

    from framehall.db.session import create_engine, create_sessionmaker
    from framehall.events.bus import PUBLISHER, EventPublisher
    from framehall.users.service import UserNotFoundError, recover_account

    async def reset() -> str | None:
        engine = create_engine(settings)
        # Closes the account's open sockets right away; without Redis they
        # close at their next revalidation.
        redis = Redis.from_url(
            settings.redis_url.get_secret_value(), socket_connect_timeout=2, socket_timeout=2
        )
        publisher = EventPublisher(redis)
        try:
            async with create_sessionmaker(engine, info={PUBLISHER: publisher})() as session:
                try:
                    _, temporary = await recover_account(session, username, enable=enable)
                except UserNotFoundError:
                    return None
                return temporary
        finally:
            await publisher.drain()
            await redis.aclose()
            await engine.dispose()

    configure_logging(settings)
    temporary = asyncio.run(reset())
    if temporary is None:
        print(f"No account named {username!r}.", file=sys.stderr)
        return 1
    print(
        "Temporary password (shown once; it must be changed at the next sign-in, "
        "and every session of the account was signed out):",
        file=sys.stderr,
    )
    print(temporary)
    return 0


def _worker_check(settings: Settings, max_age: float | None) -> int:
    from framehall.jobs.health import check_health, default_max_age, health_file_path

    if max_age is not None and max_age <= 0:
        print("--max-age must be positive", file=sys.stderr)
        return 2
    healthy, message = check_health(
        health_file_path(settings.worker_health_file),
        max_age or default_max_age(settings.job_poll_seconds),
    )
    print(message, file=sys.stdout if healthy else sys.stderr)
    return 0 if healthy else 1


def _worker(settings: Settings, queues_spec: str | None, *, burst: bool) -> int:
    from datetime import timedelta

    from redis.asyncio import Redis

    from framehall.db.session import create_engine, create_sessionmaker
    from framehall.events.bus import PUBLISHER
    from framehall.events.hints import HintPublisher
    from framehall.jobs.health import health_file_path
    from framehall.jobs.registry import load_job_types
    from framehall.jobs.worker import WorkerConfig, run_worker

    try:
        queues = (
            parse_worker_queues(queues_spec, {**QUEUE_CONCURRENCY, **settings.worker_queues})
            if queues_spec
            else settings.worker_queues
        )
    except ValueError as exc:
        print(f"Invalid --queues: {exc}", file=sys.stderr)
        return 2
    configure_logging(settings)
    config = WorkerConfig(
        queues=queues,
        lease=timedelta(seconds=settings.job_lease_seconds),
        poll_interval=settings.job_poll_seconds,
        shutdown_grace=settings.worker_shutdown_grace_seconds,
        retention=timedelta(days=settings.job_retention_days),
        health_file=health_file_path(settings.worker_health_file),
    )

    async def work() -> None:
        engine = create_engine(settings)
        redis = Redis.from_url(settings.redis_url.get_secret_value())
        # Jobs announce their changes as hints, never on the event bus: Core
        # reads the rows and makes the events (Security CONT-06).
        publisher = HintPublisher(redis)
        try:
            await run_worker(
                create_sessionmaker(engine, info={PUBLISHER: publisher}),
                config,
                registry=load_job_types(),
                redis=redis,
                burst=burst,
                settings=settings,
            )
        finally:
            await publisher.drain()
            await redis.aclose()
            await engine.dispose()

    asyncio.run(work())
    return 0


def _openapi(output: Path | None, check: Path | None) -> int:
    from framehall.api import openapi

    if check is not None:
        if openapi.is_current(check):
            return 0
        print(
            f"{check} does not match the API. Regenerate it: "
            "uv run framehall openapi --output openapi.json",
            file=sys.stderr,
        )
        return 1
    if output is None:
        sys.stdout.write(openapi.render(openapi.openapi_document()))
    else:
        openapi.export(output)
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

    worker = sub.add_parser("worker", help="run background jobs")
    worker.add_argument(
        "--queues",
        help="queues with concurrency, e.g. 'default=2,media=1' or 'transcode' "
        "(default: FRAMEHALL_WORKER_QUEUES)",
    )
    worker.add_argument("--burst", action="store_true", help="exit when no job is ready")
    worker.add_argument(
        "--check",
        action="store_true",
        help="health check: exit 0 if the worker on this host reported recently and "
        "reaches its database (reads FRAMEHALL_WORKER_HEALTH_FILE only)",
    )
    worker.add_argument(
        "--max-age",
        type=float,
        help="with --check: seconds a report stays valid (default: 60, or 4 poll intervals)",
    )

    sub.add_parser("migrate", help="apply database migrations up to the latest revision")
    sub.add_parser("check-config", help="print the effective settings with secrets masked")
    sub.add_parser(
        "setup-token",
        help="issue a new first-run setup token (only while no SUPERADMIN exists)",
    )

    users = sub.add_parser("users", help="account recovery on the server host")
    users_sub = users.add_subparsers(dest="users_command", required=True)
    reset = users_sub.add_parser(
        "reset-password",
        help="give an account a temporary password and sign out its sessions",
    )
    reset.add_argument("username", help="the account's username")
    reset.add_argument("--enable", action="store_true", help="also enable a disabled account")

    spec = sub.add_parser(
        "openapi", help="print or write the OpenAPI document (needs no configuration)"
    )
    target = spec.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path, help="write the document to this file")
    target.add_argument(
        "--check", type=Path, help="exit 1 if this file differs from the current document"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "openapi":
        return _openapi(args.output, args.check)
    settings = _load_settings()
    if settings is None:
        return 2
    if args.command == "serve":
        return _serve(settings, args.host, args.port)
    if args.command == "worker" and args.check:
        return _worker_check(settings, args.max_age)
    if args.command == "worker":
        return _worker(settings, args.queues, burst=args.burst)
    if args.command == "migrate":
        return _migrate(settings)
    if args.command == "setup-token":
        return _setup_token(settings)
    if args.command == "users":
        return _reset_password(settings, args.username, enable=args.enable)
    return _check_config(settings)
