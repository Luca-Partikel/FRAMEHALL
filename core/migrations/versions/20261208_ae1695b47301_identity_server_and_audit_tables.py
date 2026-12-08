"""Identity, session, server and audit tables (WP-B1).

Creates ``server_instance``, ``users``, ``profiles``, ``auth_sessions`` and
``audit_events`` and generates the server id. Enumerations are text columns
with check constraints (docs/DATABASE.md). The downgrade drops every table and
with it all accounts, sessions and audit records.

Revision ID: ae1695b47301
Revises:
Create Date: 2026-12-08 01:15:33.519358
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from framehall.db.ids import uuid7

revision: str = "ae1695b47301"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USER_ROLES = ("superadmin", "admin", "user", "child")
CLIENT_PLATFORMS = ("web", "ios", "ipados", "tvos", "other")
REVOCATION_REASONS = (
    "logout",
    "revoked_by_user",
    "revoked_by_admin",
    "refresh_token_reuse",
    "password_changed",
    "user_disabled",
)


def _one_of(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "server_instance",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("singleton", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_server_instance")),
        sa.UniqueConstraint("singleton", name=op.f("uq_server_instance_singleton")),
        sa.CheckConstraint("singleton", name=op.f("ck_server_instance_singleton")),
    )
    server_instance = sa.table("server_instance", sa.column("id", sa.Uuid()))
    op.bulk_insert(server_instance, [{"id": uuid7()}])

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
        sa.CheckConstraint(
            "username ~ '^[a-z0-9][a-z0-9._-]{2,31}$'", name=op.f("ck_users_username_format")
        ),
        sa.CheckConstraint(_one_of("role", USER_ROLES), name=op.f("ck_users_role")),
        sa.CheckConstraint(
            "password_hash LIKE '$argon2id$%'", name=op.f("ck_users_password_hash_argon2id")
        ),
    )

    op.create_table(
        "profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=50), nullable=False),
        sa.Column("is_child", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("max_age_rating", sa.SmallInteger(), nullable=True),
        sa.Column("language", sa.String(length=35), nullable=True),
        sa.Column("pin_hash", sa.Text(), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profiles")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "user_id", "display_name", name=op.f("uq_profiles_user_id_display_name")
        ),
        sa.CheckConstraint(
            "char_length(display_name) BETWEEN 1 AND 50",
            name=op.f("ck_profiles_display_name_length"),
        ),
        sa.CheckConstraint(
            "max_age_rating BETWEEN 0 AND 21", name=op.f("ck_profiles_max_age_rating_range")
        ),
        sa.CheckConstraint(
            "NOT is_child OR max_age_rating IS NOT NULL",
            name=op.f("ck_profiles_child_age_rating"),
        ),
        sa.CheckConstraint(
            "language ~ '^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$'",
            name=op.f("ck_profiles_language_format"),
        ),
        sa.CheckConstraint(
            "pin_hash LIKE '$argon2id$%'", name=op.f("ck_profiles_pin_hash_argon2id")
        ),
    )

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("access_token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refresh_token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("device_name", sa.String(length=100), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("client_version", sa.String(length=50), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=32), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            name=op.f("fk_auth_sessions_profile_id_profiles"),
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("access_token_hash", name=op.f("uq_auth_sessions_access_token_hash")),
        sa.UniqueConstraint("refresh_token_hash", name=op.f("uq_auth_sessions_refresh_token_hash")),
        sa.CheckConstraint(
            "octet_length(access_token_hash) = 32",
            name=op.f("ck_auth_sessions_access_token_hash_length"),
        ),
        sa.CheckConstraint(
            "octet_length(refresh_token_hash) = 32",
            name=op.f("ck_auth_sessions_refresh_token_hash_length"),
        ),
        sa.CheckConstraint(
            "char_length(device_name) BETWEEN 1 AND 100",
            name=op.f("ck_auth_sessions_device_name_length"),
        ),
        sa.CheckConstraint(
            _one_of("platform", CLIENT_PLATFORMS), name=op.f("ck_auth_sessions_platform")
        ),
        sa.CheckConstraint(
            _one_of("revoked_reason", REVOCATION_REASONS),
            name=op.f("ck_auth_sessions_revoked_reason"),
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoked_reason IS NULL)",
            name=op.f("ck_auth_sessions_revoked_reason_present"),
        ),
    )
    op.create_index(op.f("ix_auth_sessions_user_id"), "auth_sessions", ["user_id"])
    op.create_index(op.f("ix_auth_sessions_profile_id"), "auth_sessions", ["profile_id"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("target_type", sa.String(length=50), nullable=True),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        sa.CheckConstraint(
            "action ~ '^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$'",
            name=op.f("ck_audit_events_action_format"),
        ),
        sa.CheckConstraint(
            "target_type ~ '^[a-z][a-z0-9_]*$'", name=op.f("ck_audit_events_target_type_format")
        ),
        sa.CheckConstraint(
            "target_id IS NULL OR target_type IS NOT NULL",
            name=op.f("ck_audit_events_target_id_has_type"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(details) = 'object'", name=op.f("ck_audit_events_details_is_object")
        ),
    )
    op.create_index(op.f("ix_audit_events_actor_user_id"), "audit_events", ["actor_user_id"])


def downgrade() -> None:
    # Destroys all accounts, sessions, audit records and the server id.
    op.drop_table("audit_events")
    op.drop_table("auth_sessions")
    op.drop_table("profiles")
    op.drop_table("users")
    op.drop_table("server_instance")
