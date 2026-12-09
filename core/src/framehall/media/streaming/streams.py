"""What a playback session streams, as Core and the transcode worker both see it.

A session freezes its decision and HLS segment plan when it starts
(``framehall.playback``). Copied video is written as one piece per keyframe,
so both sides also need the keyframes the plan was made from; they are read
from the database once per file and kept in a small cache.
"""

from __future__ import annotations

import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from framehall.config import Settings
from framehall.library.keyframes import stored_keyframes
from framehall.library.models import MediaVersion
from framehall.media.decision import PlaybackDecision, StreamAction
from framehall.media.errors import MediaPathError
from framehall.media.layout import PieceKind, StreamLayout, segment_pieces
from framehall.media.segments import SegmentPlan
from framehall.playback.models import PlaybackSession

__all__ = [
    "TRANSCODE_FOLDER",
    "SessionStream",
    "forget_keyframes",
    "piece_kind",
    "session_stream",
    "stream_layout",
    "transcode_root",
]

TRANSCODE_FOLDER = "transcode"
# The same rule as the table's check on output_dir: one folder name.
_OUTPUT_DIR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
_KEYFRAME_CACHE_SIZE = 32
_keyframes: OrderedDict[tuple[uuid.UUID, str], tuple[float, ...]] = OrderedDict()


@dataclass(frozen=True, slots=True)
class SessionStream:
    """The frozen decision and plan of an HLS session, and how its pieces are cut."""

    decision: PlaybackDecision
    plan: SegmentPlan
    kind: PieceKind
    keyframes: tuple[float, ...]
    """Keyframe times of the file (copied video); empty for encoded video."""

    @property
    def audio_streams(self) -> tuple[int, ...]:
        """Audio streams served as renditions, the chosen one first; empty: audio is muxed.

        The stream's tracks are the video, then these streams in this order.
        """
        decision = self.decision
        if not decision.audio_renditions or decision.audio is None or decision.video is None:
            return ()
        return (
            decision.audio.stream_index,
            *(plan.stream_index for plan in decision.audio_renditions),
        )

    @property
    def piece_count(self) -> int:
        return len(self.keyframes) if self.kind is PieceKind.GOP else self.plan.count

    def segment_pieces(self, segment: int) -> range:
        """The pieces of ``segment``, joined in this order (``ValueError`` outside the plan)."""
        return segment_pieces(self.kind, self.plan, segment, self.keyframes)

    def first_piece(self, position: float) -> int:
        """The first piece of the segment that plays at ``position`` (seconds from 0)."""
        segment = self.plan.segment_at(self.plan.starts[0] + max(position, 0.0))
        return self.segment_pieces(segment).start

    def piece_time(self, piece: int) -> float:
        """Start of ``piece`` on the file's timeline."""
        if self.kind is PieceKind.GOP:
            return self.keyframes[min(piece, len(self.keyframes) - 1)]
        return self.plan.starts[min(piece, self.plan.count - 1)]

    def pieces_within(self, piece: int, seconds: float) -> int:
        """The last piece that starts at most ``seconds`` after ``piece`` starts."""
        limit = self.piece_time(piece) + seconds
        last = piece
        while last + 1 < self.piece_count and self.piece_time(last + 1) <= limit:
            last += 1
        return last


def transcode_root(settings: Settings) -> Path:
    """The transcode cache: read-write for the transcode worker, read-only for Core."""
    return settings.data_dir / TRANSCODE_FOLDER


def piece_kind(decision: PlaybackDecision) -> PieceKind:
    copied = decision.video is not None and decision.video.action is StreamAction.COPY
    return PieceKind.GOP if copied else PieceKind.SEGMENT


def stream_layout(settings: Settings, output_dir: str | None, kind: PieceKind) -> StreamLayout:
    """The layout of a session's stream: a folder of the transcode cache named by the server.

    The folder name comes from the session row (never from a request) and is
    checked again here (Security RC-3).
    """
    if output_dir is None or not _OUTPUT_DIR.fullmatch(output_dir):
        msg = "the playback session has no usable stream folder"
        raise MediaPathError(msg)
    root = transcode_root(settings)
    return StreamLayout(root / output_dir, kind, root=root)


async def session_stream(
    db: AsyncSession, session: PlaybackSession, version: MediaVersion
) -> SessionStream | None:
    """The stream of an HLS session; ``None`` for a file, or when keyframes are missing.

    ``version`` must be the session's version with the session's fingerprint.
    """
    if session.plan is None:
        return None
    decision = PlaybackDecision.model_validate(session.decision)
    plan = SegmentPlan.model_validate(session.plan)
    kind = piece_kind(decision)
    keyframes: tuple[float, ...] = ()
    if kind is PieceKind.GOP:
        found = await _cached_keyframes(db, version)
        if found is None:
            return None
        keyframes = found
    return SessionStream(decision=decision, plan=plan, kind=kind, keyframes=keyframes)


async def _cached_keyframes(db: AsyncSession, version: MediaVersion) -> tuple[float, ...] | None:
    key = (version.id, version.fingerprint)
    cached = _keyframes.get(key)
    if cached is not None:
        _keyframes.move_to_end(key)
        return cached
    index = await stored_keyframes(db, version)
    if index is None:
        return None
    _keyframes[key] = index.times
    while len(_keyframes) > _KEYFRAME_CACHE_SIZE:
        _keyframes.popitem(last=False)
    return index.times


def forget_keyframes() -> None:
    """Empty the keyframe cache (tests)."""
    _keyframes.clear()
