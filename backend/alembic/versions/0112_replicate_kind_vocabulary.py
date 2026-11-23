"""Name a planned unit's replicate kind ``independent``, ``grouped`` or ``unspecified``.

``independent`` declares that the planned unit is independent of every other planned unit.
``grouped`` declares that it is not independent of the other planned units in its replicate
group. fermPlot reserves "technical replicate" for a repeated measurement on one run, which
an acquisition's technical replicate label identifies (docs/contracts/study-effects.md,
"Runs to units").

The upgrade rewrites every design unit's replicate kind in place and replaces
``chk_experiment_design_units_replicate_kind``. No declaration, fit or inputs digest
changes, so alpha upgrades in place and needs no corpus reload. A saved response-table
artifact keeps the payload it was captured with, so one captured before this revision
reads as unsupported until it is refreshed (docs/contracts/artifacts.md).

The downgrade rewrites the rows back and restores the previous check.

Revision ID: replicate_vocab_20261123_01
Revises: source_profile_idx_20261122_01
Create Date: 2026-11-23
"""

from alembic import op

revision = "replicate_vocab_20261123_01"
down_revision = "source_profile_idx_20261122_01"
branch_labels = None
depends_on = None

_TABLE = "experiment_design_units"
_CHECK = "chk_experiment_design_units_replicate_kind"
_RENAMES = (("biological", "independent"), ("technical", "grouped"))


def _rewrite(pairs: tuple[tuple[str, str], ...]) -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_TABLE} IN SHARE ROW EXCLUSIVE MODE")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    cases = " ".join(f"WHEN '{old}' THEN '{new}'" for old, new in pairs)
    olds = ", ".join(f"'{old}'" for old, _ in pairs)
    op.execute(
        f"UPDATE {_TABLE} SET replicate_kind = CASE replicate_kind {cases} END "
        f"WHERE replicate_kind IN ({olds})"
    )
    kinds = ", ".join(f"'{new}'" for _, new in pairs)
    op.create_check_constraint(_CHECK, _TABLE, f"replicate_kind IN ({kinds}, 'unspecified')")


def upgrade() -> None:
    """Rewrite the replicate kinds and allow only the new vocabulary."""
    _rewrite(_RENAMES)


def downgrade() -> None:
    """Rewrite the replicate kinds back and restore the previous check."""
    _rewrite(tuple((new, old) for old, new in _RENAMES))
