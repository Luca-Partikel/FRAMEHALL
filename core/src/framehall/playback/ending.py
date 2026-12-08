"""Ending playback sessions (Security ST-4, ST-5).

Kept free of heavy imports: the sign-in and profile services call it.
``resolve_stream`` already refuses a session whose sign-in session ended or
switched profile; these functions also end the rows, cancel the FFmpeg run
and tell the player, so that nothing keeps running until the sweep.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.auth.models import AuthSession
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import PLAYBACK_SESSION_ENDED
from framehall.jobs.models import Job, JobInterruption, JobState
from framehall.jobs.service import database_now, transition
from framehall.playback.models import EndedReason, PlaybackSession, PlaybackState
from framehall.playback.tokens import IDLE_TIMEOUT


@dataclass(frozen=True, slots=True)
class EndedSession:
    id: uuid.UUID
    auth_session_id: uuid.UUID
    reason: EndedReason
    output_dir: str | None


async def _cancel_runs(db: AsyncSession, job_ids: Sequence[uuid.UUID]) -> None:
    """Cancel the FFmpeg runs of ended sessions (a running one at its next heartbeat)."""
    if not job_ids:
        return
    jobs = await db.scalars(
        select(Job)
        .where(Job.id.in_(job_ids))
        .order_by(Job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now: datetime | None = None
    for job in jobs:
        if job.state.is_final:
            continue
        if job.state == JobState.RUNNING:
            job.interruption = JobInterruption.CANCEL
        else:
            now = now or await database_now(db)
            transition(db, job, JobState.CANCELLED, now=now)


async def end_sessions(
    db: AsyncSession,
    condition: ColumnElement[bool],
    reason: EndedReason,
    *,
    notify: bool = True,
) -> list[EndedSession]:
    """End every live session matching ``condition``; the caller commits.

    With ``notify``, ``playback.session.ended`` goes to the sign-in session
    of each one once ``db`` commits.
    """
    rows = (
        await db.execute(
            update(PlaybackSession)
            .where(condition, PlaybackSession.state != PlaybackState.ENDED)
            .values(state=PlaybackState.ENDED, ended_reason=reason, ended_at=datetime.now(UTC))
            .returning(
                PlaybackSession.id,
                PlaybackSession.auth_session_id,
                PlaybackSession.transcode_job_id,
                PlaybackSession.output_dir,
            )
            .execution_options(synchronize_session="fetch")
        )
    ).all()
    await _cancel_runs(db, [row.transcode_job_id for row in rows if row.transcode_job_id])
    ended = [EndedSession(row.id, row.auth_session_id, reason, row.output_dir) for row in rows]
    if notify:
        for session in ended:
            publish_after_commit(
                db,
                Event(
                    PLAYBACK_SESSION_ENDED,
                    {"session_id": session.id, "reason": reason.value},
                    Audience.for_sessions(session.auth_session_id),
                ),
            )
    return ended


async def end_for_auth_sessions(
    db: AsyncSession, auth_session_ids: Sequence[uuid.UUID]
) -> list[EndedSession]:
    """Sign-out, revocation, password change or a disabled account (ST-4).

    No event: the sockets of those sign-in sessions are closed anyway.
    """
    if not auth_session_ids:
        return []
    return await end_sessions(
        db,
        PlaybackSession.auth_session_id.in_(auth_session_ids),
        EndedReason.SIGNED_OUT,
        notify=False,
    )


async def end_for_profile_switch(
    db: AsyncSession, auth_session_id: uuid.UUID, profile_id: uuid.UUID
) -> list[EndedSession]:
    """The sign-in session selected ``profile_id``: its other profiles' sessions end (ST-5)."""
    return await end_sessions(
        db,
        and_(
            PlaybackSession.auth_session_id == auth_session_id,
            PlaybackSession.profile_id != profile_id,
        ),
        EndedReason.PROFILE_CHANGED,
    )


async def end_for_profile(db: AsyncSession, profile_id: uuid.UUID) -> list[EndedSession]:
    """A profile's restriction changed or it is being deleted: its sessions end."""
    return await end_sessions(
        db, PlaybackSession.profile_id == profile_id, EndedReason.PROFILE_CHANGED
    )


async def end_stale_sessions(db: AsyncSession) -> list[EndedSession]:
    """End sessions past their limit, idle ones, and those whose sign-in ended or
    switched profile. For the Media Engine's sweep; the caller commits and then
    deletes the ended sessions' output folders."""
    now = datetime.now(UTC)
    # The transcoder's role reads only these columns of auth_sessions
    # (Security CONT-06): no "SELECT *", which needs every column.
    signed_out = (
        select(AuthSession.id)
        .where(
            AuthSession.id == PlaybackSession.auth_session_id,
            or_(
                AuthSession.revoked_at.is_not(None),
                AuthSession.refresh_expires_at <= now,
                AuthSession.expires_at <= now,
            ),
        )
        .exists()
    )
    switched = (
        select(AuthSession.id)
        .where(
            AuthSession.id == PlaybackSession.auth_session_id,
            or_(
                AuthSession.profile_id.is_(None),
                AuthSession.profile_id != PlaybackSession.profile_id,
            ),
        )
        .exists()
    )
    ended = await end_sessions(db, signed_out, EndedReason.SIGNED_OUT, notify=False)
    ended += await end_sessions(db, switched, EndedReason.PROFILE_CHANGED)
    ended += await end_sessions(db, PlaybackSession.expires_at <= now, EndedReason.EXPIRED)
    ended += await end_sessions(
        db, PlaybackSession.last_request_at <= now - IDLE_TIMEOUT, EndedReason.IDLE
    )
    return ended
