"""Search: titles and names compared without case, accents or punctuation.

``framehall_fold(text)`` is the form both sides of a search comparison take:
NFKD, combining marks removed, lower case, ``ß`` as ``ss``, every run of
punctuation and spaces one space. Trigram indexes on the folded titles and
names serve ``LIKE '%...%'`` and similarity ("did you mean").

Revision ID: e6f674e4b4e9
Revises: 05d02150bbae
Create Date: 2026-12-08 11:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e6f674e4b4e9"
down_revision: str | None = "05d02150bbae"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A SQL-standard body is parsed once, here: later changes to search_path
# cannot change what it calls.
FOLD = r"""
CREATE FUNCTION framehall_fold(value text) RETURNS text
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN pg_catalog.btrim(
        pg_catalog.regexp_replace(
            pg_catalog.replace(
                pg_catalog.lower(
                    pg_catalog.regexp_replace(
                        pg_catalog.normalize(value, 'NFKD'),
                        U&'[\0300-\036F\1AB0-\1AFF\1DC0-\1DFF\20D0-\20FF\FE20-\FE2F]',
                        '',
                        'g'
                    )
                ),
                U&'\00DF',
                'ss'
            ),
            U&'[\0001-\002F\003A-\0040\005B-\0060\007B-\00BF\2000-\206F\3000-\303F]+',
            ' ',
            'g'
        )
    )
"""


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(FOLD)
    op.execute(
        "CREATE INDEX ix_media_items_title_fold ON media_items "
        "USING gin (framehall_fold(title) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_media_items_original_title_fold ON media_items "
        "USING gin (framehall_fold(original_title) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_people_name_fold ON people USING gin (framehall_fold(name) gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_people_name_fold")
    op.execute("DROP INDEX ix_media_items_original_title_fold")
    op.execute("DROP INDEX ix_media_items_title_fold")
    op.execute("DROP FUNCTION framehall_fold(text)")
    # pg_trgm stays: other objects of the database may use it.
