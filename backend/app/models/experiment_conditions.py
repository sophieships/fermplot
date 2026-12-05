"""Planned and recorded experiment factor assignments and retained legacy evidence."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.models.base import Base
from app.models.core import vocabulary_check


class ConditionKind(StrEnum):
    """Whether an assignment states what was planned or what was recorded."""

    PLANNED = "planned"
    RECORDED = "recorded"


class ConditionAssignment(Base):
    """Factor value planned for a unit or recorded during a run's binding to it.

    Exactly one typed value is set; a missing value is an absent row, never zero. A
    database trigger requires the value column to match the pinned version's kind and a
    categorical value to be one of that version's declared levels. A correction supersedes
    the row instead of rewriting it.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        unit_id: Planned unit the value applies to.
        binding_id: The execution interval for a recorded value, null for a planned value.
        factor_id: Stable factor identity.
        factor_version_id: Factor version the value was authored against.
        kind: ``ConditionKind``; planned and recorded values coexist.
        value_numeric: Finite decimal for a numeric factor.
        value_categorical: Approved level for a categorical factor.
        provenance: Where a recorded value came from; required when recorded.
        reason: Why a recorded value was entered or corrected.
        actor_name: Display name of the authoring principal.
        actor_principal_id: Principal identifier, when registered.
        change_id: Change that authored this row.
        superseded_at: When a correction replaced this row, else null while current.
        superseded_by_change_id: Change that superseded this row.
        created_at: Timestamp of creation.
    """

    __tablename__ = "condition_assignments"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("kind", ConditionKind), name="chk_condition_assignments_kind"
        ),
        CheckConstraint(
            "(kind = 'recorded') = (binding_id IS NOT NULL)", name="chk_condition_binding_kind"
        ),
        CheckConstraint(
            "(value_numeric IS NULL) <> (value_categorical IS NULL)",
            name="chk_condition_assignments_one_value",
        ),
        # PostgreSQL numeric treats NaN as equal to NaN, so it can be excluded explicitly.
        CheckConstraint(
            "value_numeric IS NULL OR value_numeric NOT IN "
            "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name="chk_condition_assignments_numeric_finite",
        ),
        CheckConstraint(
            "value_numeric IS NULL OR (scale(value_numeric) <= 18 AND "
            "length(replace(abs(value_numeric)::text, '.', '')) <= 38)",
            name="chk_condition_assignments_numeric_precision",
        ),
        CheckConstraint(
            "kind <> 'recorded' OR provenance IS NOT NULL",
            name="chk_condition_assignments_recorded_provenance",
        ),
        CheckConstraint(
            "kind = 'recorded' OR (provenance IS NULL AND reason IS NULL)",
            name="chk_condition_assignments_planned_no_provenance",
        ),
        CheckConstraint(
            "(superseded_at IS NULL) = (superseded_by_change_id IS NULL)",
            name="chk_condition_assignments_superseded_change",
        ),
        ForeignKeyConstraint(
            ["unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_design_units.id",
                "experiment_design_units.experiment_id",
                "experiment_design_units.workspace_id",
            ],
            name="condition_assignments_unit_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["binding_id", "unit_id", "experiment_id", "workspace_id"],
            [
                "experiment_unit_bindings.id",
                "experiment_unit_bindings.unit_id",
                "experiment_unit_bindings.experiment_id",
                "experiment_unit_bindings.workspace_id",
            ],
            name="condition_assignments_binding_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["factor_version_id", "factor_id", "experiment_id", "workspace_id"],
            [
                "factor_definition_versions.id",
                "factor_definition_versions.factor_id",
                "factor_definition_versions.experiment_id",
                "factor_definition_versions.workspace_id",
            ],
            name="condition_assignments_factor_version_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="condition_assignments_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["superseded_by_change_id", "experiment_id", "workspace_id"],
            [
                "experiment_changes.id",
                "experiment_changes.experiment_id",
                "experiment_changes.workspace_id",
            ],
            name="condition_assignments_superseded_by_change_id_fkey",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "uq_condition_assignments_planned_current",
            "unit_id",
            "factor_id",
            unique=True,
            postgresql_where=text("kind = 'planned' AND superseded_at IS NULL"),
        ),
        Index(
            "uq_condition_assignments_recorded_current",
            "binding_id",
            "factor_id",
            unique=True,
            postgresql_where=text("kind = 'recorded' AND superseded_at IS NULL"),
        ),
        Index("idx_condition_assignments_factor_id", "factor_id"),
        Index(
            "idx_condition_assignments_current_unit",
            "unit_id",
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index("idx_condition_assignments_binding_id", "binding_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    binding_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    factor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    factor_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric(), nullable=True)
    value_categorical: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provenance: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_principal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    change_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    superseded_by_change_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )


class ConditionAssignmentQuarantine(Base):
    """Retained legacy recorded assignment with no provable execution binding.

    Attributes:
        id: Original assignment ID.
        experiment_id: Owning experiment.
        workspace_id: Workspace of the experiment.
        assignment: Complete original assignment row, including supersession evidence.
    """

    __tablename__ = "condition_assignments_quarantine"
    __table_args__ = (
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="condition_quarantine_experiment_fkey",
            ondelete="CASCADE",
        ),
        Index("idx_condition_quarantine_experiment", "experiment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assignment: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
