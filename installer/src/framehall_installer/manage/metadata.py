"""Storing or removing the TMDB key of an installation.

Core and the metadata worker read ``config/secrets/tmdb_api_key`` when they
start, and a plain ``docker compose up`` leaves them running because their
configuration does not change with the file. So the key is written, then
both are recreated, then FRAMEHALL must answer as ready again.
"""

from __future__ import annotations

from framehall_installer.manage.installation import Installation, Log
from framehall_installer.manage.operation import Operation, OperationError, Task
from framehall_installer.plan.commands import CommandFailedError
from framehall_installer.plan.executor import START_WAIT_SECONDS, compose_argv
from framehall_installer.plan.plan import StepKind
from framehall_installer.plan.tmdb import CORE_UID, write_tmdb_key

# The services that read the key (deploy/compose.yaml).
KEY_READERS = ("core", "metadata")


def compose_services(installation: Installation) -> list[str]:
    """The services of the installed Compose project; raises when Compose cannot say."""
    output = installation.commands.output(
        compose_argv("config", "--services"), cwd=installation.compose_dir
    )
    return output.split()


def tmdb_key_operation(
    installation: Installation, key: str | None, *, owner: int = CORE_UID
) -> Operation:
    """Store ``key`` (None: remove the key) and restart its readers."""

    def store(log: Log) -> None:
        path = write_tmdb_key(installation.data_root, key or "", owner=owner)
        log(f"{'stored' if key else 'emptied'} {path}")

    def restart(log: Log) -> None:
        try:
            installation.commands.run(
                compose_argv(
                    "up",
                    "--detach",
                    "--wait",
                    "--wait-timeout",
                    str(START_WAIT_SECONDS),
                    "--no-deps",
                    "--force-recreate",
                    *KEY_READERS,
                ),
                cwd=installation.compose_dir,
                on_line=log,
                timeout=START_WAIT_SECONDS + 300,
            )
        except CommandFailedError as exc:
            reason = "Core may refuse the key: see" if key else "See"
            raise OperationError(
                f"{exc}. {reason} 'docker compose logs core metadata' in {installation.compose_dir}"
            ) from None

    def check(log: Log) -> None:
        installation.step(StepKind.CHECK_READY, log)

    return Operation(
        name="tmdb-key",
        title="Store the TMDB key" if key else "Remove the TMDB key",
        tasks=(
            Task(
                title="Store the TMDB key" if key else "Remove the TMDB key",
                action=store,
                details=(
                    "config/secrets/tmdb_api_key, readable only by Core and the metadata "
                    "worker; never shown or logged",
                ),
            ),
            Task(
                title="Restart Core and the metadata worker",
                action=restart,
                details=("docker compose up --no-deps --force-recreate core metadata",),
            ),
            Task(title="Check that FRAMEHALL is ready", action=check),
        ),
        success=(
            "The TMDB key is stored: movies and shows get details and covers from TMDB."
            if key
            else "The TMDB key is removed: only TVmaze answers, for shows."
        ),
    )
