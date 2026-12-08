"""Jobs in tests run with the database role of the process that runs them.

In production each queue's jobs run in a process that connects as its own
restricted role (framehall.db.roles, Security CONT-06). Tests connect as the
tables' owner, so the job sessions they make switch to that role with
``SET LOCAL ROLE`` at the start of every transaction: every test of a job
handler is also a test of the role's grants and row-level security.

Jobs of types that are not registered (test-only types) keep the owner.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from framehall.db import roles
from framehall.jobs.types import JOB_TYPES

ROLE_KEY: Final = "framehall.tests.job_role"


def role_for_queue(queue: str) -> str | None:
    return {
        "sources": roles.DOWNLOADER_ROLE,
        "media": roles.WORKER_ROLE,
        "transcode": roles.TRANSCODER_ROLE,
        "copies": roles.TRANSCODER_ROLE,
        "metadata": roles.METADATA_ROLE,
        "default": roles.SUBSCRIPTIONS_ROLE,
    }.get(queue)


def role_for_job_type(name: str) -> str | None:
    job_type = JOB_TYPES.get(name)
    return None if job_type is None else role_for_queue(job_type.queue)


def role_for_queues(queues: Any) -> str | None:
    found = {role_for_queue(queue) for queue in queues}
    return found.pop() if len(found) == 1 else None


def as_role(
    sessions: async_sessionmaker[AsyncSession], role: str | None
) -> async_sessionmaker[AsyncSession]:
    """``sessions`` whose transactions run as ``role`` (unchanged for ``None``)."""
    if role is None or not isinstance(sessions, async_sessionmaker):
        return sessions
    options: dict[str, Any] = dict(sessions.kw)
    info = {**(options.pop("info", None) or {}), ROLE_KEY: role}
    return async_sessionmaker(class_=sessions.class_, info=info, **options)


@event.listens_for(Session, "after_begin")
def _switch_role(session: Session, _transaction: Any, connection: Any) -> None:
    role = session.info.get(ROLE_KEY)
    if role is not None:
        connection.exec_driver_sql(f"SET LOCAL ROLE {role}")
