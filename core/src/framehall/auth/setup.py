"""First-run setup token (ADR-0006).

While no SUPERADMIN exists, Core keeps a one-time setup token in
``<config_dir>/setup-token`` (mode 0600). The setup wizard sends it together
with the first administrator's credentials; creating that account consumes
the token. There are no default credentials.

The token is created when the API starts and setup is still required, and on
demand with ``framehall setup-token`` (installer, recovery). It is logged once
when created, as ADR-0006 specifies, so ``docker compose logs`` shows it.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import structlog
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.auth.tokens import SETUP_TOKEN_PREFIX, new_token
from framehall.config import Settings
from framehall.users.models import User, UserRole

log = structlog.get_logger(__name__)

SETUP_TOKEN_FILE = "setup-token"  # noqa: S105 - a file name


def setup_token_path(settings: Settings) -> Path:
    return settings.config_dir / SETUP_TOKEN_FILE


async def setup_required(session: AsyncSession) -> bool:
    """True while no SUPERADMIN account exists."""
    has_superadmin = await session.scalar(select(exists().where(User.role == UserRole.SUPERADMIN)))
    return not has_superadmin


def write_setup_token(settings: Settings) -> str:
    """Create a new setup token, replacing any previous one, and return it."""
    path = setup_token_path(settings)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = new_token(SETUP_TOKEN_PREFIX)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()
        raise
    return token


def read_setup_token(settings: Settings) -> str | None:
    try:
        value = setup_token_path(settings).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return value or None


def remove_setup_token(settings: Settings) -> None:
    try:
        setup_token_path(settings).unlink()
    except FileNotFoundError:
        return
    except OSError as exc:
        # Setup is complete either way: the token is useless once a SUPERADMIN exists.
        log.warning("setup_token_not_removed", path=str(setup_token_path(settings)), error=str(exc))


async def ensure_setup_token(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """At startup: issue a setup token if setup is required and none exists."""
    async with sessionmaker() as session:
        required = await setup_required(session)
    path = setup_token_path(settings)
    if not required:
        remove_setup_token(settings)
        return
    if read_setup_token(settings) is not None:
        log.warning("setup_required", path=str(path), hint="use the setup token in this file")
        return
    code = write_setup_token(settings)
    # Logged once, on purpose (ADR-0006): the operator needs it to open the wizard.
    log.warning("setup_required", path=str(path), setup_code=code)
