"""Libraries, roots, media items and versions, and watch progress (WP-B9, WP-B10).

Creates ``libraries``, ``library_roots``, ``media_items``, ``media_versions``
and ``watch_progress``. Enumerations are text columns with check constraints
(docs/DATABASE.md). The downgrade drops the tables and with them every
library, item and progress record; media files are never touched.

Revision ID: c574852fce7c
Revises: 249a384ddf87
Create Date: 2026-12-08 05:40:44.287384
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c574852fce7c"
down_revision: str | None = "249a384ddf87"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "libraries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=35), nullable=True),
        sa.Column("scan_state", sa.String(length=32), server_default="idle", nullable=False),
        sa.Column("scan_job_id", sa.Uuid(), nullable=True),
        sa.Column("scan_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scan_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scan_error", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('movies', 'shows', 'music', 'videos')", name=op.f("ck_libraries_kind")
        ),
        sa.CheckConstraint(
            "scan_state IN ('idle', 'queued', 'running', 'failed')",
            name=op.f("ck_libraries_scan_state"),
        ),
        sa.CheckConstraint(
            "language ~ '^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$'",
            name=op.f("ck_libraries_language_format"),
        ),
        sa.CheckConstraint(
            "scan_state <> 'running' OR scan_started_at IS NOT NULL",
            name=op.f("ck_libraries_running_scan_started"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(name)) BETWEEN 1 AND 100", name=op.f("ck_libraries_name_length")
        ),
        sa.ForeignKeyConstraint(
            ["scan_job_id"],
            ["jobs.id"],
            name=op.f("fk_libraries_scan_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_libraries")),
    )
    op.create_index(op.f("ix_libraries_scan_job_id"), "libraries", ["scan_job_id"], unique=False)
    op.create_index(
        "uq_libraries_lower_name", "libraries", [sa.literal_column("lower(name)")], unique=True
    )
    op.create_table(
        "library_roots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("library_id", sa.Uuid(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "left(path, 1) = '/' AND char_length(path) <= 4096",
            name=op.f("ck_library_roots_path_absolute"),
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_library_roots_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_library_roots")),
        sa.UniqueConstraint("path", name=op.f("uq_library_roots_path")),
    )
    op.create_index(
        op.f("ix_library_roots_library_id"), "library_roots", ["library_id"], unique=False
    )
    op.create_table(
        "media_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("library_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("show_id", sa.Uuid(), nullable=True),
        sa.Column("match_key", sa.String(length=1200), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("sort_title", sa.String(length=500), nullable=False),
        sa.Column("original_title", sa.String(length=500), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("release_date", sa.Date(), nullable=True),
        sa.Column("overview", sa.Text(), nullable=True),
        sa.Column("age_rating", sa.SmallInteger(), nullable=True),
        sa.Column(
            "genres", postgresql.ARRAY(sa.String(length=100)), server_default="{}", nullable=False
        ),
        sa.Column(
            "studios", postgresql.ARRAY(sa.String(length=200)), server_default="{}", nullable=False
        ),
        sa.Column(
            "external_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "metadata_state", sa.String(length=32), server_default="unmatched", nullable=False
        ),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("episode_number", sa.Integer(), nullable=True),
        sa.Column("episode_number_end", sa.Integer(), nullable=True),
        sa.Column("disc_number", sa.Integer(), nullable=True),
        sa.Column("track_number", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('movie', 'show', 'season', 'episode', 'artist', 'album', 'track', 'video')",
            name=op.f("ck_media_items_kind"),
        ),
        sa.CheckConstraint(
            "metadata_state IN ('unmatched', 'matched', 'needs_confirmation', 'manual')",
            name=op.f("ck_media_items_metadata_state"),
        ),
        sa.CheckConstraint(
            "(kind IN ('season', 'episode')) = (show_id IS NOT NULL)",
            name=op.f("ck_media_items_show_id"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(external_ids) = 'object'", name=op.f("ck_media_items_external_ids_object")
        ),
        sa.CheckConstraint(
            "age_rating BETWEEN 0 AND 21", name=op.f("ck_media_items_age_rating_range")
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 500", name=op.f("ck_media_items_title_length")
        ),
        sa.CheckConstraint(
            "duration_seconds >= 0", name=op.f("ck_media_items_duration_not_negative")
        ),
        sa.CheckConstraint(
            "season_number >= 0 AND episode_number >= 0"
            " AND episode_number_end >= episode_number"
            " AND disc_number >= 0 AND track_number >= 0",
            name=op.f("ck_media_items_numbers_not_negative"),
        ),
        sa.CheckConstraint("year BETWEEN 1800 AND 2200", name=op.f("ck_media_items_year_range")),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_media_items_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["media_items.id"],
            name=op.f("fk_media_items_parent_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["show_id"],
            ["media_items.id"],
            name=op.f("fk_media_items_show_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_items")),
        sa.UniqueConstraint(
            "library_id", "match_key", name=op.f("uq_media_items_library_id_match_key")
        ),
    )
    op.create_index(
        "ix_media_items_library_id_created_at",
        "media_items",
        ["library_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_media_items_library_id_kind_sort_title",
        "media_items",
        ["library_id", "kind", "sort_title"],
        unique=False,
    )
    op.create_index(op.f("ix_media_items_parent_id"), "media_items", ["parent_id"], unique=False)
    op.create_index(op.f("ix_media_items_show_id"), "media_items", ["show_id"], unique=False)
    op.create_table(
        "media_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("library_id", sa.Uuid(), nullable=False),
        sa.Column("root_id", sa.Uuid(), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("edition", sa.String(length=200), nullable=True),
        sa.Column("part", sa.SmallInteger(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("mtime_ns", sa.BigInteger(), nullable=False),
        sa.Column("container", sa.String(length=100), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("bitrate", sa.BigInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("video_codec", sa.String(length=32), nullable=True),
        sa.Column("hdr", sa.String(length=32), nullable=True),
        sa.Column("analysis", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("analysis_state", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("analysis_error", sa.String(length=64), nullable=True),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "external_subtitles",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "analysis_state IN ('pending', 'analyzed', 'failed')",
            name=op.f("ck_media_versions_analysis_state"),
        ),
        sa.CheckConstraint(
            "(analysis_state = 'analyzed') = (analysis IS NOT NULL)",
            name=op.f("ck_media_versions_analysis_when_analyzed"),
        ),
        sa.CheckConstraint(
            "char_length(relative_path) BETWEEN 1 AND 4096 AND left(relative_path, 1) <> '/'",
            name=op.f("ck_media_versions_relative_path_format"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(external_subtitles) = 'array'",
            name=op.f("ck_media_versions_external_subtitles_array"),
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_media_versions_size_not_negative")),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_media_versions_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["library_id"],
            ["libraries.id"],
            name=op.f("fk_media_versions_library_id_libraries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["root_id"],
            ["library_roots.id"],
            name=op.f("fk_media_versions_root_id_library_roots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_versions")),
        sa.UniqueConstraint(
            "root_id", "relative_path", name=op.f("uq_media_versions_root_id_relative_path")
        ),
    )
    op.create_index(op.f("ix_media_versions_item_id"), "media_versions", ["item_id"], unique=False)
    op.create_index(
        op.f("ix_media_versions_library_id"), "media_versions", ["library_id"], unique=False
    )
    op.create_table(
        "watch_progress",
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("position_seconds", sa.Float(), server_default="0", nullable=False),
        sa.Column("completed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("play_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_played_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "play_count >= 0", name=op.f("ck_watch_progress_play_count_not_negative")
        ),
        sa.CheckConstraint(
            "position_seconds >= 0", name=op.f("ck_watch_progress_position_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_watch_progress_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            name=op.f("fk_watch_progress_profile_id_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("profile_id", "item_id", name=op.f("pk_watch_progress")),
    )
    op.create_index(op.f("ix_watch_progress_item_id"), "watch_progress", ["item_id"], unique=False)
    op.create_index(
        "ix_watch_progress_profile_id_last_played_at",
        "watch_progress",
        ["profile_id", "last_played_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_watch_progress_profile_id_last_played_at", table_name="watch_progress")
    op.drop_index(op.f("ix_watch_progress_item_id"), table_name="watch_progress")
    op.drop_table("watch_progress")
    op.drop_index(op.f("ix_media_versions_library_id"), table_name="media_versions")
    op.drop_index(op.f("ix_media_versions_item_id"), table_name="media_versions")
    op.drop_table("media_versions")
    op.drop_index(op.f("ix_media_items_show_id"), table_name="media_items")
    op.drop_index(op.f("ix_media_items_parent_id"), table_name="media_items")
    op.drop_index("ix_media_items_library_id_kind_sort_title", table_name="media_items")
    op.drop_index("ix_media_items_library_id_created_at", table_name="media_items")
    op.drop_table("media_items")
    op.drop_index(op.f("ix_library_roots_library_id"), table_name="library_roots")
    op.drop_table("library_roots")
    op.drop_index("uq_libraries_lower_name", table_name="libraries")
    op.drop_index(op.f("ix_libraries_scan_job_id"), table_name="libraries")
    op.drop_table("libraries")
