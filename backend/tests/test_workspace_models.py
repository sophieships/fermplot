"""Model-level contracts for workspace ownership and memberships."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, UniqueConstraint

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


def test_direct_owners_have_nullable_workspace_foreign_keys():
    for model in DIRECT_OWNERS:
        column = model.__table__.c.workspace_id
        foreign_keys = {fk.target_fullname for fk in column.foreign_keys}

        assert column.nullable is True
        assert foreign_keys == {"workspaces.id"}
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
