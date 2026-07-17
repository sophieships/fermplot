"""Model-level contracts for workspace ownership and memberships."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.models.domain import (
    AnalysisRun,
    CurationAction,
    DataSource,
    Experiment,
    Measurement,
    MeasurementType,
    MetricRevision,
    Role,
    Run,
    Unit,
    UploadedFile,
    Workspace,
    WorkspaceMembership,
)
from app.models.settings import SystemSetting

DIRECT_OWNERS = (
    Experiment,
    Run,
    UploadedFile,
    DataSource,
    Measurement,
    AnalysisRun,
    CurationAction,
)


def test_direct_owners_have_required_workspace_foreign_keys():
    for model in DIRECT_OWNERS:
        column = model.__table__.c.workspace_id
        foreign_keys = {fk.target_fullname for fk in column.foreign_keys}

        assert column.nullable is False
        assert "workspaces.id" in foreign_keys
        assert any(
            isinstance(constraint, UniqueConstraint)
            and [item.name for item in constraint.columns] == ["id", "workspace_id"]
            for constraint in model.__table__.constraints
        )


def test_workspace_status_vocabulary_is_database_constrained():
    checks = {
        str(constraint.sqltext)
        for constraint in Workspace.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }

    assert "status IN ('active','archived','quarantined')" in checks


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


def test_global_reference_models_have_no_workspace_owner():
    for model in (MeasurementType, MetricRevision, Unit, Role, SystemSetting):
        assert "workspace_id" not in model.__table__.c


def test_direct_owner_links_include_workspace_in_foreign_keys():
    expected = {
        Run: {
            ("experiment_id", "workspace_id"),
        },
        DataSource: {
            ("run_id", "workspace_id"),
            ("uploaded_file_id", "workspace_id"),
        },
        Measurement: {
            ("run_id", "workspace_id"),
            ("file_id", "workspace_id"),
        },
        AnalysisRun: {
            ("run_id", "workspace_id"),
            ("uploaded_file_id", "workspace_id"),
        },
        CurationAction: {
            ("reversed_action_id", "workspace_id"),
            ("reversed_by_action_id", "workspace_id"),
        },
    }

    for model, required_columns in expected.items():
        composite_columns = {
            tuple(column.name for column in constraint.columns)
            for constraint in model.__table__.constraints
            if isinstance(constraint, ForeignKeyConstraint)
            and len(constraint.columns) > 1
        }
        assert required_columns <= composite_columns


def test_measurement_run_delete_is_restricted():
    run_link = next(
        constraint
        for constraint in Measurement.__table__.constraints
        if isinstance(constraint, ForeignKeyConstraint)
        and tuple(column.name for column in constraint.columns)
        == ("run_id", "workspace_id")
    )

    assert run_link.ondelete == "RESTRICT"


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
