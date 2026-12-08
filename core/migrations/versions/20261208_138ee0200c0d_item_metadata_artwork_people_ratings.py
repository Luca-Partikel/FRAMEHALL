"""Provider metadata for items: artwork, people, ratings and match state (WP-B11).

Adds ``item_artwork`` (images downloaded from TMDB or TVmaze, stored under
the data directory), ``people`` and ``item_people`` (cast and crew),
``item_ratings``, and columns on ``media_items`` for the tagline, runtime,
certification, the matched provider entry, the ``.nfo`` lock, when the item
was last identified and refreshed, and the candidates of an uncertain match.
The downgrade drops them; stored image files stay until deleted by hand.

Revision ID: 138ee0200c0d
Revises: 20a8d612299a
Create Date: 2026-12-08 08:09:42.748170
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "138ee0200c0d"
down_revision: str | None = "20a8d612299a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "people",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("provider_id", sa.String(length=40), nullable=False),
        sa.Column("image_file", sa.String(length=64), nullable=True),
        sa.Column("image_content_type", sa.String(length=20), nullable=True),
        sa.Column("image_source_url", sa.Text(), nullable=True),
        sa.Column("image_version", sa.Integer(), server_default="0", nullable=False),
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
            "image_file IS NULL OR image_file ~ '^[0-9a-f]{32}\\.(jpg|png|webp)$'",
            name=op.f("ck_people_image_file_format"),
        ),
        sa.CheckConstraint(
            "(image_file IS NULL) = (image_content_type IS NULL)",
            name=op.f("ck_people_image_complete"),
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 500", name=op.f("ck_people_name_length")
        ),
        sa.CheckConstraint("image_version >= 0", name=op.f("ck_people_image_version_not_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_people")),
        sa.UniqueConstraint("image_file", name=op.f("uq_people_image_file")),
        sa.UniqueConstraint("provider", "provider_id", name=op.f("uq_people_provider_provider_id")),
    )
    op.create_table(
        "item_artwork",
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "poster",
                "backdrop",
                "logo",
                "thumb",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("file_name", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=20), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name=op.f("ck_item_artwork_content_type"),
        ),
        sa.CheckConstraint(
            "file_name ~ '^[0-9a-f]{32}\\.(jpg|png|webp)$'",
            name=op.f("ck_item_artwork_file_name_format"),
        ),
        sa.CheckConstraint(
            "char_length(source_url) <= 4096", name=op.f("ck_item_artwork_source_url_length")
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_item_artwork_size_positive")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_item_artwork_version_positive")),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_item_artwork_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id", "kind", name=op.f("pk_item_artwork")),
        sa.UniqueConstraint("file_name", name=op.f("uq_item_artwork_file_name")),
    )
    op.create_table(
        "item_people",
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "cast",
                "director",
                "writer",
                "creator",
                name="role",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("character", sa.String(length=500), nullable=True),
        sa.CheckConstraint("position >= 0", name=op.f("ck_item_people_position_not_negative")),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_item_people_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["people.id"],
            name=op.f("fk_item_people_person_id_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id", "role", "position", name=op.f("pk_item_people")),
    )
    op.create_index("ix_item_people_person_id", "item_people", ["person_id"], unique=False)
    op.create_table(
        "item_ratings",
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("votes", sa.Integer(), nullable=True),
        sa.CheckConstraint("value BETWEEN 0 AND 10", name=op.f("ck_item_ratings_value_range")),
        sa.CheckConstraint("votes >= 0", name=op.f("ck_item_ratings_votes_not_negative")),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["media_items.id"],
            name=op.f("fk_item_ratings_item_id_media_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("item_id", "source", name=op.f("pk_item_ratings")),
    )
    op.add_column("media_items", sa.Column("tagline", sa.String(length=500), nullable=True))
    op.add_column("media_items", sa.Column("runtime_minutes", sa.SmallInteger(), nullable=True))
    op.add_column("media_items", sa.Column("certification", sa.String(length=20), nullable=True))
    op.add_column(
        "media_items", sa.Column("metadata_provider", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "media_items", sa.Column("metadata_provider_id", sa.String(length=40), nullable=True)
    )
    op.add_column(
        "media_items",
        sa.Column("metadata_locked", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "media_items", sa.Column("metadata_checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "media_items", sa.Column("metadata_refreshed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "media_items",
        sa.Column("match_candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_media_items_runtime_not_negative"), "media_items", "runtime_minutes >= 0"
    )
    op.create_check_constraint(
        op.f("ck_media_items_metadata_provider_complete"),
        "media_items",
        "(metadata_provider IS NULL) = (metadata_provider_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_media_items_match_candidates_array"),
        "media_items",
        "match_candidates IS NULL OR jsonb_typeof(match_candidates) = 'array'",
    )


def downgrade() -> None:
    for name in ("match_candidates_array", "metadata_provider_complete", "runtime_not_negative"):
        op.drop_constraint(op.f(f"ck_media_items_{name}"), "media_items", type_="check")
    op.drop_column("media_items", "match_candidates")
    op.drop_column("media_items", "metadata_refreshed_at")
    op.drop_column("media_items", "metadata_checked_at")
    op.drop_column("media_items", "metadata_locked")
    op.drop_column("media_items", "metadata_provider_id")
    op.drop_column("media_items", "metadata_provider")
    op.drop_column("media_items", "certification")
    op.drop_column("media_items", "runtime_minutes")
    op.drop_column("media_items", "tagline")
    op.drop_table("item_ratings")
    op.drop_index("ix_item_people_person_id", table_name="item_people")
    op.drop_table("item_people")
    op.drop_table("item_artwork")
    op.drop_table("people")
