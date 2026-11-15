"""Make ``fermplot_csv_v3`` the parser a data source records when its writer names none.

The plain CSV parser now refuses a file it cannot read in full, so it records itself as
``fermplot_csv_v3`` and the registry no longer implements ``fermplot_csv_v2``. The corpus
loader writes sources without naming a parser, so the column default moves with it.
Stored rows keep the parser they were read with: the interpretation is immutable, and a
``fermplot_csv_v2`` source answers ``source_interpretation_unsupported`` on reprocess.
Alpha needs a corpus reload before its sources can be reprocessed.

The downgrade restores the ``fermplot_csv_v2`` default and leaves stored rows alone.

Revision ID: parser_csv_v3_20261114_01
Revises: drop_screening_20261109_01
Create Date: 2026-11-14
"""

from alembic import op

revision = "parser_csv_v3_20261114_01"
down_revision = "drop_screening_20261109_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Default ``data_sources.parser_version`` to ``fermplot_csv_v3``."""
    op.execute(
        "ALTER TABLE public.data_sources ALTER COLUMN parser_version "
        "SET DEFAULT 'fermplot_csv_v3'"
    )


def downgrade() -> None:
    """Default ``data_sources.parser_version`` to ``fermplot_csv_v2`` again."""
    op.execute(
        "ALTER TABLE public.data_sources ALTER COLUMN parser_version "
        "SET DEFAULT 'fermplot_csv_v2'"
    )
