"""Let a corpus load ledger end ``limited``.

A load that stops at its ``--limit`` ends its ledger ``limited`` instead of leaving it
``running``, so a stopped load is told apart from a crashed one. The downgrade returns
``limited`` ledgers to ``running``, which the next load takes over.

Revision ID: corpus_limited_20261107_01
Revises: reverser_pair_20261107_01
Create Date: 2026-11-07
"""

from alembic import op

revision = "corpus_limited_20261107_01"
down_revision = "reverser_pair_20261107_01"
branch_labels = None
depends_on = None

_CHECK = "chk_corpus_loads_status"


def upgrade() -> None:
    """Add ``limited`` to the ledger status vocabulary."""
    op.drop_constraint(_CHECK, "corpus_loads", type_="check")
    op.create_check_constraint(
        _CHECK,
        "corpus_loads",
        "status IN ('pending','running','limited','completed','failed')",
    )


def downgrade() -> None:
    """Return ``limited`` ledgers to ``running`` and drop the value."""
    op.execute("UPDATE corpus_loads SET status = 'running' WHERE status = 'limited'")
    op.drop_constraint(_CHECK, "corpus_loads", type_="check")
    op.create_check_constraint(
        _CHECK,
        "corpus_loads",
        "status IN ('pending','running','completed','failed')",
    )
