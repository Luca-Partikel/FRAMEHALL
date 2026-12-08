"""Libraries, roots, media items, versions and watch progress."""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from framehall.db.base import Base, CreatedAt, Timestamps, UUIDPrimaryKey, text_enum
from framehall.jobs.models import Job
from framehall.media import KeyframeSource
from framehall.profiles.models import (
    LANGUAGE_MAX_LENGTH,
    LANGUAGE_PATTERN,
    MAX_AGE_RATING_LIMIT,
    Profile,
)

LIBRARY_NAME_MAX_LENGTH = 100
TITLE_MAX_LENGTH = 500
GENRE_MAX_LENGTH = 100
STUDIO_MAX_LENGTH = 200
MATCH_KEY_MAX_LENGTH = 1200
MAX_PATH_LENGTH = 4096


class LibraryKind(enum.StrEnum):
    MOVIES = "movies"
    SHOWS = "shows"
    MUSIC = "music"
    VIDEOS = "videos"


class ScanState(enum.StrEnum):
    IDLE = "idle"
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"


class ItemKind(enum.StrEnum):
    MOVIE = "movie"
    SHOW = "show"
    SEASON = "season"
    EPISODE = "episode"
    ARTIST = "artist"
    ALBUM = "album"
    TRACK = "track"
    VIDEO = "video"


# Items that stand for files (have versions); the others group them.
PLAYABLE_KINDS = frozenset({ItemKind.MOVIE, ItemKind.EPISODE, ItemKind.TRACK, ItemKind.VIDEO})


class MetadataState(enum.StrEnum):
    UNMATCHED = "unmatched"
    MATCHED = "matched"
    NEEDS_CONFIRMATION = "needs_confirmation"
    # Edited by an administrator; scans no longer change title, year or rating.
    MANUAL = "manual"


class AnalysisState(enum.StrEnum):
    PENDING = "pending"
    ANALYZED = "analyzed"
    FAILED = "failed"


class Library(UUIDPrimaryKey, Timestamps, Base):
    """A named set of folders of one kind. Names are unique, ignoring case."""

    __tablename__ = "libraries"
    __table_args__ = (
        CheckConstraint(
            f"char_length(btrim(name)) BETWEEN 1 AND {LIBRARY_NAME_MAX_LENGTH}", name="name_length"
        ),
        CheckConstraint(f"language ~ '{LANGUAGE_PATTERN}'", name="language_format"),
        CheckConstraint(
            "scan_state <> 'running' OR scan_started_at IS NOT NULL", name="running_scan_started"
        ),
        Index("uq_libraries_lower_name", func.lower(text("name")), unique=True),
    )

    name: Mapped[str] = mapped_column(String(LIBRARY_NAME_MAX_LENGTH))
    kind: Mapped[LibraryKind] = mapped_column(text_enum(LibraryKind, name="kind"))
    # Preferred metadata language (BCP 47); NULL: the server's default.
    language: Mapped[str | None] = mapped_column(String(LANGUAGE_MAX_LENGTH))
    scan_state: Mapped[ScanState] = mapped_column(
        text_enum(ScanState, name="scan_state"), default=ScanState.IDLE, server_default="idle"
    )
    scan_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(Job.id, ondelete="SET NULL"), index=True
    )
    scan_started_at: Mapped[datetime | None]
    scan_finished_at: Mapped[datetime | None]
    # Code of the last failed scan (a ``JobError`` code), NULL after a good one.
    scan_error: Mapped[str | None] = mapped_column(String(64))
    # A scan was asked for while one was running: the running scan walks the
    # library once more when it is done, so nothing added meanwhile is missed.
    scan_again: Mapped[bool] = mapped_column(default=False, server_default=false())


class LibraryRoot(UUIDPrimaryKey, CreatedAt, Base):
    """A folder of a library, stored as its resolved real path.

    Roots never overlap: no root is inside another (checked by the service
    under a lock, because a unique constraint cannot express it).
    """

    __tablename__ = "library_roots"
    __table_args__ = (
        CheckConstraint(
            f"left(path, 1) = '/' AND char_length(path) <= {MAX_PATH_LENGTH}", name="path_absolute"
        ),
    )

    library_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Library.id, ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(Text, unique=True)


class MediaItem(UUIDPrimaryKey, Timestamps, Base):
    """A movie, show, season, episode, artist, album, track or personal video.

    ``match_key`` identifies the item within its library across scans (for
    example ``movie:the matrix:1999``), so that a renamed or replaced file
    keeps its item and watch progress. ``age_rating`` of seasons and episodes
    follows their show, that of tracks their album, so content filters need
    no joins. ``own_age_rating`` is the rating an episode's own ``.nfo`` gave
    it: the episode then has the higher of the two (Security LIB-2).
    """

    __tablename__ = "media_items"
    __table_args__ = (
        UniqueConstraint("library_id", "match_key"),
        CheckConstraint(
            f"char_length(title) BETWEEN 1 AND {TITLE_MAX_LENGTH}", name="title_length"
        ),
        CheckConstraint(
            f"age_rating BETWEEN 0 AND {MAX_AGE_RATING_LIMIT}", name="age_rating_range"
        ),
        CheckConstraint(
            f"own_age_rating BETWEEN 0 AND {MAX_AGE_RATING_LIMIT}", name="own_age_rating_range"
        ),
        CheckConstraint("year BETWEEN 1800 AND 2200", name="year_range"),
        CheckConstraint(
            "season_number >= 0 AND episode_number >= 0 AND episode_number_end >= episode_number"
            " AND disc_number >= 0 AND track_number >= 0",
            name="numbers_not_negative",
        ),
        CheckConstraint("duration_seconds >= 0", name="duration_not_negative"),
        CheckConstraint("jsonb_typeof(external_ids) = 'object'", name="external_ids_object"),
        CheckConstraint("(kind IN ('season', 'episode')) = (show_id IS NOT NULL)", name="show_id"),
        Index("ix_media_items_library_id_kind_sort_title", "library_id", "kind", "sort_title"),
        Index("ix_media_items_library_id_created_at", "library_id", "created_at"),
    )

    library_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Library.id, ondelete="CASCADE"))
    kind: Mapped[ItemKind] = mapped_column(text_enum(ItemKind, name="kind"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_items.id", ondelete="CASCADE"), index=True
    )
    # The show of a season or episode.
    show_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("media_items.id", ondelete="CASCADE"), index=True
    )
    match_key: Mapped[str] = mapped_column(String(MATCH_KEY_MAX_LENGTH))
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    sort_title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    original_title: Mapped[str | None] = mapped_column(String(TITLE_MAX_LENGTH))
    year: Mapped[int | None] = mapped_column(SmallInteger)
    release_date: Mapped[date | None] = mapped_column(Date)
    overview: Mapped[str | None] = mapped_column(Text)
    age_rating: Mapped[int | None] = mapped_column(SmallInteger)
    own_age_rating: Mapped[int | None] = mapped_column(SmallInteger)
    genres: Mapped[list[str]] = mapped_column(
        ARRAY(String(GENRE_MAX_LENGTH)), default=list, server_default="{}"
    )
    studios: Mapped[list[str]] = mapped_column(
        ARRAY(String(STUDIO_MAX_LENGTH)), default=list, server_default="{}"
    )
    external_ids: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    metadata_state: Mapped[MetadataState] = mapped_column(
        text_enum(MetadataState, name="metadata_state"),
        default=MetadataState.UNMATCHED,
        server_default="unmatched",
    )
    season_number: Mapped[int | None] = mapped_column(Integer)
    episode_number: Mapped[int | None] = mapped_column(Integer)
    # Last episode of a file holding several (S01E01-E02).
    episode_number_end: Mapped[int | None] = mapped_column(Integer)
    disc_number: Mapped[int | None] = mapped_column(Integer)
    track_number: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[float | None] = mapped_column(Float)


class MediaVersion(UUIDPrimaryKey, Timestamps, Base):
    """One file of a playable item (several files of one movie are versions).

    ``relative_path`` is relative to the root; the server path is never sent
    to clients except administrators. ``analysis`` is the Media Engine's
    ``MediaAnalysis`` as JSON; the scalar columns repeat what lists need.
    """

    __tablename__ = "media_versions"
    __table_args__ = (
        UniqueConstraint("root_id", "relative_path"),
        CheckConstraint(
            f"char_length(relative_path) BETWEEN 1 AND {MAX_PATH_LENGTH}"
            " AND left(relative_path, 1) <> '/'",
            name="relative_path_format",
        ),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
        CheckConstraint(
            "(analysis_state = 'analyzed') = (analysis IS NOT NULL)", name="analysis_when_analyzed"
        ),
        CheckConstraint(
            "jsonb_typeof(external_subtitles) = 'array'", name="external_subtitles_array"
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaItem.id, ondelete="CASCADE"), index=True
    )
    library_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Library.id, ondelete="CASCADE"), index=True
    )
    root_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(LibraryRoot.id, ondelete="CASCADE"))
    relative_path: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)
    # Label shown to choose a version ("Director's Cut", "2160p").
    edition: Mapped[str | None] = mapped_column(String(200))
    part: Mapped[int | None] = mapped_column(SmallInteger)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mtime_ns: Mapped[int] = mapped_column(BigInteger)
    container: Mapped[str | None] = mapped_column(String(100))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    bitrate: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    video_codec: Mapped[str | None] = mapped_column(String(32))
    hdr: Mapped[str | None] = mapped_column(String(32))
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    analysis_state: Mapped[AnalysisState] = mapped_column(
        text_enum(AnalysisState, name="analysis_state"),
        default=AnalysisState.PENDING,
        server_default="pending",
    )
    # Code of the last failed analysis (``media_*``), NULL otherwise.
    analysis_error: Mapped[str | None] = mapped_column(String(64))
    analyzed_at: Mapped[datetime | None]
    # Subtitle files next to the video: [{"path", "language", "forced", "sdh", "format"}].
    external_subtitles: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )

    @property
    def fingerprint(self) -> str:
        """Changes when the file is replaced or rewritten (size and modification time)."""
        return f"{self.size_bytes}:{self.mtime_ns}"


class MediaVersionKeyframes(Base):
    """Keyframe times of a version's video stream, for copied (remuxed) HLS.

    Separate from ``media_versions`` so that browse queries never load the
    list (about 11,000 values for three hours at one-second GOPs). Valid only
    for the file it was read from: ``file_fingerprint`` must equal the
    version's fingerprint.
    """

    __tablename__ = "media_version_keyframes"
    __table_args__ = (
        CheckConstraint("stream_index >= 0", name="stream_index_not_negative"),
        CheckConstraint("cardinality(times) >= 1", name="times_not_empty"),
        CheckConstraint("jsonb_typeof(stream_starts) = 'object'", name="stream_starts_object"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaVersion.id, ondelete="CASCADE"), primary_key=True
    )
    stream_index: Mapped[int] = mapped_column(Integer)
    file_fingerprint: Mapped[str] = mapped_column(String(64))
    times: Mapped[list[float]] = mapped_column(ARRAY(Float(precision=53)))
    # First timestamp of every stream of the file: {"0": 0.0, "1": 0.021}.
    stream_starts: Mapped[dict[str, float]] = mapped_column(JSONB)
    source: Mapped[KeyframeSource] = mapped_column(text_enum(KeyframeSource, name="source"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class WatchProgress(Base):
    """Where a profile stopped in an item, and whether it finished it."""

    __tablename__ = "watch_progress"
    __table_args__ = (
        CheckConstraint("position_seconds >= 0", name="position_not_negative"),
        CheckConstraint("play_count >= 0", name="play_count_not_negative"),
        Index("ix_watch_progress_profile_id_last_played_at", "profile_id", "last_played_at"),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Profile.id, ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaItem.id, ondelete="CASCADE"), primary_key=True, index=True
    )
    position_seconds: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    completed: Mapped[bool] = mapped_column(default=False, server_default=false())
    play_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # When the client says it played (offline clients sync later); the newest wins.
    last_played_at: Mapped[datetime]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class WatchlistEntry(Base):
    """An item a profile keeps on its watchlist ("My list")."""

    __tablename__ = "watchlist_entries"
    __table_args__ = (Index("ix_watchlist_entries_profile_id_added_at", "profile_id", "added_at"),)

    profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Profile.id, ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(MediaItem.id, ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(server_default=func.now())
