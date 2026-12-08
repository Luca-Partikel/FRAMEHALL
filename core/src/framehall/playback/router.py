"""``/api/v1/playback/sessions``: start, report and stop playback (WP-B10).

The media URLs themselves (``/api/v1/stream/...``) are the Media Engine's
stream router.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.api.errors import ProblemDetails
from framehall.auth.dependencies import CurrentPrincipal
from framehall.db.session import get_session
from framehall.jobs.service import wake_workers
from framehall.media import Reason
from framehall.playback import service
from framehall.playback.schemas import (
    PlaybackProgress,
    PlaybackSessionCreate,
    PlaybackSessionOut,
)
from framehall.profiles.restrictions import restriction_for

router = APIRouter(prefix="/playback", tags=["playback"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {
        code: {"model": ProblemDetails, "content": {"application/problem+json": {}}}
        for code in codes
    }


async def _wake(db: AsyncSession, request: Request) -> None:
    redis: Redis = request.app.state.redis
    await wake_workers(db, redis)


@router.post(
    "/sessions",
    status_code=status.HTTP_201_CREATED,
    summary="Start playing an item",
    description="Chooses the version and mode (Direct Play, remux, direct stream or "
    "transcode) for the player's capabilities and returns the media URL. The URL "
    "carries a stream token in its path: never put it into the page URL, history or "
    "storage, and never show it. `409 profile_required` without an active profile; "
    "`422 playback_not_possible` with `reasons` when nothing works; "
    "`429 playback_session_limit` beyond 5 sessions per account; `503 transcode_capacity` "
    "or `503 playback_preparing` with `Retry-After`.",
    responses=_problems(401, 404, 409, 422, 429, 503),
)
async def start_playback_session(
    body: PlaybackSessionCreate, principal: CurrentPrincipal, db: DbSession, request: Request
) -> PlaybackSessionOut:
    restriction = await restriction_for(db, principal)
    try:
        started = await service.start_session(db, principal, restriction, body)
    except service.PlaybackPreparingError:
        await _wake(db, request)  # the keyframe job was queued
        raise
    await db.commit()
    await _wake(db, request)
    session = started.session
    return PlaybackSessionOut(
        id=session.id,
        item_id=session.item_id,
        version_id=session.version_id,
        mode=session.mode,
        delivery=session.delivery,
        url=started.url,
        subtitles=started.subtitles,
        duration_seconds=started.duration_seconds,
        start_seconds=session.start_seconds,
        reasons=list[Reason](started.decision.reasons),
        decision=started.decision,
        expires_at=session.expires_at,
    )


@router.post(
    "/sessions/{session_id}/progress",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Report the position",
    description="Every 10 seconds while playing: keeps the session alive and saves the "
    "watch progress. `410 playback_session_ended` with `reason` once it ended.",
    responses=_problems(401, 404, 409, 410, 422),
)
async def report_playback_progress(
    session_id: uuid.UUID, body: PlaybackProgress, principal: CurrentPrincipal, db: DbSession
) -> Response:
    restriction = await restriction_for(db, principal)
    await service.report_progress(db, principal, restriction, session_id, body)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Stop playing",
    description="Ends a playback session of the account, from any of its devices; its "
    "conversion stops. Stopping an ended session succeeds.",
    responses=_problems(401, 404),
)
async def stop_playback_session(
    session_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    await service.stop_session(db, principal, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
