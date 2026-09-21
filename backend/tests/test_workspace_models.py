"""Model-level contracts for workspace ownership and memberships."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.models.domain import (
    AnalysisRun,
    CurationAction,
    DataSource,
    Run,
    WorkspaceMembership,
)


def test_membership_requires_exactly_one_principal_and_unique_scope():
    table = WorkspaceMembership.__table__
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    unique_columns = {
        tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }

    assert "chk_workspace_memberships_one_principal" in checks
    assert ("workspace_id", "user_id") in unique_columns
    assert ("workspace_id", "service_principal_id") in unique_columns
    assert table.c.workspace_id.nullable is False
    assert table.c.role_id.nullable is False
    assert table.c.is_active.nullable is False


def test_column_list_set_null_links_are_modelled_for_autogenerate():
    expected = {
        "runs_experiment_id_fkey": ("experiment_id",),
        "data_sources_uploaded_file_id_fkey": ("uploaded_file_id",),
        "analysis_runs_run_id_fkey": ("run_id",),
        "analysis_runs_uploaded_file_id_fkey": ("uploaded_file_id",),
        "curation_actions_reversed_action_id_fkey": ("reversed_action_id",),
        "curation_actions_reversed_by_action_id_fkey": (
            "reversed_by_action_id",
        ),
    }
    constraints = {
        constraint.name: constraint
        for model in (Run, DataSource, AnalysisRun, CurationAction)
        for constraint in model.__table__.constraints
        if isinstance(constraint, ForeignKeyConstraint)
    }

    for name, set_null_columns in expected.items():
        assert constraints[name].ondelete == "SET NULL"
        assert constraints[name].info["postgresql_set_null_columns"] == (
            set_null_columns
        )
