"""Source Manager: subscriptions and their items (WP-S6).

Creates ``source_subscriptions`` (watched playlists, channels and saved
searches, with their rules and schedule) and ``source_subscription_items``
(every item a subscription's listing showed, and what became of it), and
links a download to the subscription that created it
(``source_downloads.subscription_id``, security note SUB-2). Core alone
writes the new tables: the downloader's role gets no grant on them.

The downloader runs the new ``sources.monitor`` jobs, so its four ``jobs``
policies (Security PJ-1, ``f70518fad691``) gain that type. The cycle,
``sources.subscriptions``, runs on the ``default`` queue in the worker and
stays outside them (SUB-4).

Revision ID: a5622a78d6b9
Revises: eab9acf876fe
Create Date: 2026-12-08 11:19:22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a5622a78d6b9"
down_revision: str | None = "eab9acf876fe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The job types of the sources queue, as in f70518fad691, and the new one.
SOURCES_TYPES = (
    "sources.cleanup",
    "sources.download",
    "sources.lookup",
    "sources.refresh",
    "sources.tick",
)
NEW_TYPES = ("sources.monitor",)
SCAN = "(type = 'library.scan' AND queue = 'media')"
NOT_FULL = "NOT COALESCE((payload ->> 'full')::boolean, false)"


def _own(types: Sequence[str]) -> str:
    return "(queue = 'sources' AND type IN ({}))".format(", ".join(f"'{name}'" for name in types))


def _set_downloader_job_types(types: Sequence[str]) -> None:
    own = _own(sorted(types))
    for name, condition in (
        ("downloader_reads", f"USING ({own} OR {SCAN})"),
        ("downloader_adds", f"WITH CHECK ({own} OR ({SCAN} AND {NOT_FULL}))"),
        ("downloader_changes", f"USING ({own}) WITH CHECK ({own})"),
        ("downloader_deletes", f"USING ({own})"),
    ):
        op.execute(f"ALTER POLICY {name} ON jobs {condition}")


def upgrade() -> None:
    op.create_table(
        "source_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.String(length=40), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "playlist",
                "channel",
                "search",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column(
            "search", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column(
            "import_mode",
            sa.Enum(
                "all",
                "new",
                "future",
                "selected",
                name="import_mode",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("since", sa.Date(), nullable=True),
        sa.Column(
            "item_order",
            sa.Enum(
                "listing",
                "oldest_first",
                "newest_first",
                name="item_order",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("max_entries", sa.Integer(), nullable=False),
        sa.Column("destination", sa.Text(), nullable=True),
        sa.Column("priority", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column(
            "options", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("filename_template", sa.Text(), nullable=False),
        sa.Column(
            "rights_basis",
            sa.Enum(
                "rights_holder",
                "written_permission",
                name="rights_basis",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("rights_recorded_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("rights_recorded_by_name", sa.String(length=32), nullable=True),
        sa.Column("rights_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("paused_reason", sa.String(length=64), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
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
        sa.Column("checks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "next_check_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=64), nullable=True),
        sa.Column("check_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "job_action",
            sa.Enum(
                "list",
                "resolve",
                name="job_action",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.CheckConstraint(
            "(import_mode = 'new') = (since IS NOT NULL)",
            name=op.f("ck_source_subscriptions_since_for_new"),
        ),
        sa.CheckConstraint(
            "(kind = 'search') = (search IS NOT NULL) AND (kind = 'search') = (url IS NULL)",
            name=op.f("ck_source_subscriptions_source_given"),
        ),
        sa.CheckConstraint(
            "destination IS NULL OR (left(destination, 1) = '/'"
            " AND char_length(destination) <= 4096)",
            name=op.f("ck_source_subscriptions_destination_absolute"),
        ),
        sa.CheckConstraint(
            "provider_id ~ '^[a-z][a-z0-9-]{1,39}$'",
            name=op.f("ck_source_subscriptions_provider_id_format"),
        ),
        sa.CheckConstraint(
            "(rights_basis IS NULL) = (rights_recorded_at IS NULL)",
            name=op.f("ck_source_subscriptions_rights_recorded"),
        ),
        sa.CheckConstraint(
            "char_length(filename_template) BETWEEN 1 AND 4096",
            name=op.f("ck_source_subscriptions_filename_template_length"),
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 200", name=op.f("ck_source_subscriptions_name_length")
        ),
        sa.CheckConstraint(
            "checks >= 0 AND failures >= 0", name=op.f("ck_source_subscriptions_counters")
        ),
        sa.CheckConstraint(
            "interval_minutes BETWEEN 60 AND 10080",
            name=op.f("ck_source_subscriptions_interval_range"),
        ),
        sa.CheckConstraint(
            "job_id IS NULL OR job_action IS NOT NULL",
            name=op.f("ck_source_subscriptions_job_action_given"),
        ),
        sa.CheckConstraint(
            "max_entries BETWEEN 1 AND 5000", name=op.f("ck_source_subscriptions_max_entries_range")
        ),
        sa.CheckConstraint(
            "priority BETWEEN 0 AND 2", name=op.f("ck_source_subscriptions_priority_range")
        ),
        sa.CheckConstraint(
            "url IS NULL OR char_length(url) BETWEEN 1 AND 2048",
            name=op.f("ck_source_subscriptions_url_length"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_source_subscriptions_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["rights_recorded_by_user_id"],
            ["users.id"],
            name=op.f("fk_source_subscriptions_rights_recorded_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_source_subscriptions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_subscriptions")),
    )
    op.create_index(
        "ix_source_subscriptions_enabled_next_check_at",
        "source_subscriptions",
        ["enabled", "next_check_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_subscriptions_job_id"), "source_subscriptions", ["job_id"], unique=False
    )
    op.create_index(
        op.f("ix_source_subscriptions_rights_recorded_by_user_id"),
        "source_subscriptions",
        ["rights_recorded_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_subscriptions_user_id"), "source_subscriptions", ["user_id"], unique=False
    )
    op.create_table(
        "source_subscription_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("item_key", sa.String(length=64), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("listed", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("first_check", sa.Integer(), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "seen",
                "wanted",
                "unavailable",
                "queued",
                "skipped",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("skip_reason", sa.String(length=64), nullable=True),
        sa.Column("picked", sa.Boolean(), nullable=True),
        sa.Column("unavailable_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detail", sa.String(length=64), nullable=True),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolve_job_id", sa.Uuid(), nullable=True),
        sa.Column("download_id", sa.Uuid(), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state = 'skipped') = (skip_reason IS NOT NULL)",
            name=op.f("ck_source_subscription_items_skip_reason"),
        ),
        sa.CheckConstraint(
            "item_key ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_subscription_items_item_key_format")
        ),
        sa.CheckConstraint(
            "state <> 'queued' OR queued_at IS NOT NULL",
            name=op.f("ck_source_subscription_items_queued_time"),
        ),
        sa.CheckConstraint(
            "char_length(external_id) BETWEEN 1 AND 2048",
            name=op.f("ck_source_subscription_items_external_id_length"),
        ),
        sa.CheckConstraint(
            "char_length(url) BETWEEN 1 AND 2048",
            name=op.f("ck_source_subscription_items_url_length"),
        ),
        sa.CheckConstraint(
            "first_check >= 1", name=op.f("ck_source_subscription_items_first_check_positive")
        ),
        sa.CheckConstraint(
            "position IS NULL OR position >= 1",
            name=op.f("ck_source_subscription_items_position_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["download_id"],
            ["source_downloads.id"],
            name=op.f("fk_source_subscription_items_download_id_source_downloads"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolve_job_id"],
            ["jobs.id"],
            name=op.f("fk_source_subscription_items_resolve_job_id_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["source_subscriptions.id"],
            name=op.f("fk_source_subscription_items_subscription_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_subscription_items")),
    )
    op.create_index(
        op.f("ix_source_subscription_items_download_id"),
        "source_subscription_items",
        ["download_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_source_subscription_items_resolve_job_id"),
        "source_subscription_items",
        ["resolve_job_id"],
        unique=False,
    )
    op.create_index(
        "ix_source_subscription_items_subscription_id_state",
        "source_subscription_items",
        ["subscription_id", "state"],
        unique=False,
    )
    op.create_index(
        "uq_source_subscription_items_subscription_id_item_key",
        "source_subscription_items",
        ["subscription_id", "item_key"],
        unique=True,
    )
    op.add_column("source_downloads", sa.Column("subscription_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_source_downloads_subscription_id"),
        "source_downloads",
        ["subscription_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_source_downloads_subscription_id_source_subscriptions"),
        "source_downloads",
        "source_subscriptions",
        ["subscription_id"],
        ["id"],
        ondelete="SET NULL",
        # Checked at commit, see SourceDownload.subscription_id: deleting a
        # user would otherwise fail when the user recorded the rights basis.
        deferrable=True,
        initially="DEFERRED",
    )
    _set_downloader_job_types((*SOURCES_TYPES, *NEW_TYPES))


def downgrade() -> None:
    _set_downloader_job_types(SOURCES_TYPES)
    op.drop_constraint(
        op.f("fk_source_downloads_subscription_id_source_subscriptions"),
        "source_downloads",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_source_downloads_subscription_id"), table_name="source_downloads")
    op.drop_column("source_downloads", "subscription_id")
    op.drop_index(
        "uq_source_subscription_items_subscription_id_item_key",
        table_name="source_subscription_items",
    )
    op.drop_index(
        "ix_source_subscription_items_subscription_id_state", table_name="source_subscription_items"
    )
    op.drop_index(
        op.f("ix_source_subscription_items_resolve_job_id"), table_name="source_subscription_items"
    )
    op.drop_index(
        op.f("ix_source_subscription_items_download_id"), table_name="source_subscription_items"
    )
    op.drop_table("source_subscription_items")
    op.drop_index(op.f("ix_source_subscriptions_user_id"), table_name="source_subscriptions")
    op.drop_index(
        op.f("ix_source_subscriptions_rights_recorded_by_user_id"),
        table_name="source_subscriptions",
    )
    op.drop_index(op.f("ix_source_subscriptions_job_id"), table_name="source_subscriptions")
    op.drop_index(
        "ix_source_subscriptions_enabled_next_check_at", table_name="source_subscriptions"
    )
    op.drop_table("source_subscriptions")
