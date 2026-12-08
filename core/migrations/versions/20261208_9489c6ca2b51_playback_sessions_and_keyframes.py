"""Playback sessions and keyframes of media versions (WP-B10).

Creates ``playback_sessions`` (one player playing one version; the stream
token is stored only as its SHA-256) and ``media_version_keyframes`` (the
keyframe times of a version's video, for copied HLS). Enumerations are text
columns with check constraints (docs/DATABASE.md). The downgrade drops both
tables: running playback sessions end, and keyframes are read again.

Revision ID: 9489c6ca2b51
Revises: c574852fce7c
Create Date: 2026-12-08 06:38:04.969236
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "9489c6ca2b51"
down_revision: str | None = "c574852fce7c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_version_keyframes",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("stream_index", sa.Integer(), nullable=False),
        sa.Column("file_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("times", postgresql.ARRAY(sa.Float(precision=53)), nullable=False),
        sa.Column("stream_starts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source IN ('index', 'packets')", name=op.f("ck_media_version_keyframes_source")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(stream_starts) = 'object'",
            name=op.f("ck_media_version_keyframes_stream_starts_object"),
        ),
        sa.CheckConstraint(
            "cardinality(times) >= 1", name=op.f("ck_media_version_keyframes_times_not_empty")
        ),
        sa.CheckConstraint(
            "stream_index >= 0", name=op.f("ck_media_version_keyframes_stream_index_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["media_versions.id"],
            name=op.f("fk_media_version_keyframes_version_id_media_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("version_id", name=op.f("pk_media_version_keyframes")),
    )
    op.create_table(
        "playback_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=False),
        sa.Column("auth_session_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("file_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("delivery", sa.String(length=32), nullable=False),
        sa.Column("start_seconds", sa.Float(), server_default="0", nullable=False),
        sa.Column("request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decision", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "plan", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "video_encoder",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("transcode_job_id", sa.Uuid(), nullable=True),
        sa.Column("output_dir", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("ended_reason", sa.String(length=32), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("position_seconds", sa.Float(), nullable=True),
        sa.Column("player_state", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_request_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "mode IN ('direct_play', 'remux', 'direct_stream', 'transcode')",
            name=op.f("ck_playback_sessions_mode"),
        ),
        sa.CheckConstraint(
            "delivery IN ('file', 'hls')", name=op.f("ck_playback_sessions_delivery")
        ),
        sa.CheckConstraint(
            "state IN ('starting', 'active', 'ended')", name=op.f("ck_playback_sessions_state")
        ),
        sa.CheckConstraint(
            "ended_reason IN ('stopped', 'idle', 'expired', 'signed_out', 'profile_changed',"
            " 'replaced', 'file_changed', 'failed')",
            name=op.f("ck_playback_sessions_ended_reason"),
        ),
        sa.CheckConstraint(
            "player_state IN ('playing', 'paused', 'buffering')",
            name=op.f("ck_playback_sessions_player_state"),
        ),
        sa.CheckConstraint(
            "(delivery = 'hls') = (plan IS NOT NULL)",
            name=op.f("ck_playback_sessions_plan_for_hls"),
        ),
        sa.CheckConstraint(
            "(state = 'ended') = (ended_at IS NOT NULL AND ended_reason IS NOT NULL)",
            name=op.f("ck_playback_sessions_ended_fields"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(decision) = 'object'", name=op.f("ck_playback_sessions_decision_object")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(request) = 'object'", name=op.f("ck_playback_sessions_request_object")
        ),
        sa.CheckConstraint(
            "output_dir IS NULL OR (output_dir ~ '^[A-Za-z0-9][A-Za-z0-9._-]*$'"
            " AND char_length(output_dir) <= 255)",
            name=op.f("ck_playback_sessions_output_dir_relative"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_playback_sessions_expires_after_creation")
        ),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name=op.f("ck_playback_sessions_token_hash_length")
        ),
        sa.CheckConstraint(
            "position_seconds IS NULL OR position_seconds >= 0",
            name=op.f("ck_playback_sessions_position_not_negative"),
        ),
        sa.CheckConstraint(
            "start_seconds >= 0", name=op.f("ck_playback_sessions_start_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["users.id"],
            name=op.f("fk_playback_sessions_account_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["auth_session_id"],
            ["auth_sessions.id"],
            name=op.f("fk_playback_sessions_auth_session_id_auth_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_playback_sessions_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            name=op.f("fk_playback_sessions_profile_id_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transcode_job_id"],
            ["jobs.id"],
            name=op.f("fk_playback_sessions_transcode_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["media_versions.id"],
            name=op.f("fk_playback_sessions_version_id_media_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_playback_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_playback_sessions_token_hash")),
    )
    op.create_index(
        op.f("ix_playback_sessions_item_id"), "playback_sessions", ["item_id"], unique=False
    )
    op.create_index(
        "ix_playback_sessions_live_account_id",
        "playback_sessions",
        ["account_id"],
        unique=False,
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.create_index(
        "ix_playback_sessions_live_auth_session_id",
        "playback_sessions",
        ["auth_session_id"],
        unique=False,
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.create_index(
        "ix_playback_sessions_live_last_request_at",
        "playback_sessions",
        ["last_request_at"],
        unique=False,
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.create_index(
        op.f("ix_playback_sessions_profile_id"), "playback_sessions", ["profile_id"], unique=False
    )
    op.create_index(
        "ix_playback_sessions_state_mode", "playback_sessions", ["state", "mode"], unique=False
    )
    op.create_index(
        op.f("ix_playback_sessions_version_id"), "playback_sessions", ["version_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_playback_sessions_version_id"), table_name="playback_sessions")
    op.drop_index("ix_playback_sessions_state_mode", table_name="playback_sessions")
    op.drop_index(op.f("ix_playback_sessions_profile_id"), table_name="playback_sessions")
    op.drop_index(
        "ix_playback_sessions_live_last_request_at",
        table_name="playback_sessions",
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.drop_index(
        "ix_playback_sessions_live_auth_session_id",
        table_name="playback_sessions",
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.drop_index(
        "ix_playback_sessions_live_account_id",
        table_name="playback_sessions",
        postgresql_where=sa.text("state <> 'ended'"),
    )
    op.drop_index(op.f("ix_playback_sessions_item_id"), table_name="playback_sessions")
    op.drop_table("playback_sessions")
    op.drop_table("media_version_keyframes")
