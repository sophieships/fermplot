"""Refuse stored shapes that only releases before data generation 4 wrote.

Requires every acquisition to be ``recorded``, every analysis plan revision to name its
change and control state, every response job to pin its dependencies, every response
specification version to hold its choices, and every pilot registration to hold its
approved catalogue. The upgrade fails, and changes nothing, if a row lacks one. Alpha
needs no corpus reload beyond the slot rebuild that data generation 4 already forces.

Revision ID: retired_shapes_20261230
Revises: export_read_scope_20261228
Create Date: 2026-12-30
"""

from alembic import op

revision = "retired_shapes_20261230"
down_revision = "export_read_scope_20261228"
branch_labels = None
depends_on = None

_PLANS = "experiment_analysis_plan_revisions"
_REQUIRED = (
    (_PLANS, "has_control"),
    (_PLANS, "change_id"),
    ("experiment_response_spec_versions", "choices"),
    ("pilot_catalogue_registrations", "approved_catalogue"),
    ("response_jobs", "resolver_implementation_digest"),
    ("response_jobs", "run_data_revision"),
    ("response_jobs", "catalogue_epoch"),
    ("response_jobs", "dependency_digest"),
)
_PINNED = (
    "dependency_digest ~ '^[0-9a-f]{64}$' "
    "AND resolver_implementation_digest ~ '^[0-9a-f]{64}$' "
    "AND run_data_revision >= 0 AND catalogue_epoch >= 0"
)


def _replace_check(name: str, table: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    """Require the evidence every current writer records."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("chk_analysis_plan_change", _PLANS, type_="check")
    for table, column in _REQUIRED:
        op.alter_column(table, column, nullable=False)
    _replace_check("chk_response_jobs_dependencies", "response_jobs", _PINNED)
    _replace_check(
        "chk_acquisitions_identity_status", "acquisitions", "identity_status = 'recorded'"
    )


def downgrade() -> None:
    """Admit the earlier shapes again."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_check(
        "chk_acquisitions_identity_status",
        "acquisitions",
        "identity_status IN ('recorded', 'legacy_proven')",
    )
    for table, column in _REQUIRED:
        op.alter_column(table, column, nullable=True)
    _replace_check(
        "chk_response_jobs_dependencies",
        "response_jobs",
        "(dependency_digest IS NULL AND resolver_implementation_digest IS NULL "
        "AND run_data_revision IS NULL AND catalogue_epoch IS NULL) "
        "OR (dependency_digest IS NOT NULL AND resolver_implementation_digest IS NOT NULL "
        f"AND run_data_revision IS NOT NULL AND catalogue_epoch IS NOT NULL AND {_PINNED})",
    )
    op.create_check_constraint(
        "chk_analysis_plan_change",
        _PLANS,
        "(first_use_operation IS NOT DISTINCT FROM 'backfill') = (change_id IS NULL)",
    )
