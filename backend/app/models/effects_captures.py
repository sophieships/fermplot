"""Immutable Effects evidence and its completion and analysis plan citations."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

from app.core.artifact_vocabulary import EffectsCaptureCause
from app.models.base import Base

_SCOPE = ("experiment_id", "workspace_id")


def _scope_fk(name: str, column: str, table: str, **options) -> ForeignKeyConstraint:
    target = ("id", "response_id", *_SCOPE) if column == "capture_id" else ("id", *_SCOPE)
    return ForeignKeyConstraint(
        (column, *target[1:]),
        [f"{table}.{key}" for key in target],
        name=name,
        ondelete="CASCADE",
        **options,
    )


class ExperimentEffectsCapture(Base):
    """One exact response outcome, with the analysis plan and model that produced it."""

    __tablename__ = "experiment_effects_captures"
    __table_args__ = (
        ForeignKeyConstraint(
            _SCOPE,
            ("experiments.id", "experiments.workspace_id"),
            name="fk_effects_capture_experiment",
            ondelete="CASCADE",
        ),
        _scope_fk("fk_effects_capture_response", "response_id", "experiment_response_definitions"),
        _scope_fk(
            "fk_effects_capture_revision", "plan_revision_id", "experiment_analysis_plan_revisions"
        ),
        UniqueConstraint("response_id", "payload_digest", name="uq_effects_capture_payload"),
        UniqueConstraint("id", "response_id", *_SCOPE, name="uq_effects_capture_scope"),
        CheckConstraint(
            "cause IN ('completion', 'plan_revision', 'artifact')", name="chk_effects_capture_cause"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    response_id: Mapped[UUID]
    plan_revision_id: Mapped[UUID]
    payload: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(Text)
    inputs_digest: Mapped[str | None] = mapped_column(Text)
    model_version: Mapped[int]
    cause: Mapped[EffectsCaptureCause] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )


class ExperimentCompletionEffectsPin(Base):
    """A completion's reference to the exact fit of one response."""

    __tablename__ = "experiment_completion_effects_pins"
    __table_args__ = (
        _scope_fk(
            "fk_completion_effects_snapshot", "snapshot_id", "experiment_completion_snapshots"
        ),
        _scope_fk("fk_completion_effects_capture", "capture_id", "experiment_effects_captures"),
    )

    snapshot_id: Mapped[UUID] = mapped_column(primary_key=True)
    response_id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    capture_id: Mapped[UUID]


class ExperimentAnalysisPlanEffectsPin(Base):
    """A revision's reference to one affected response before the revision."""

    __tablename__ = "experiment_analysis_plan_effects_pins"
    __table_args__ = (
        _scope_fk(
            "fk_analysis_plan_effects_revision",
            "plan_revision_id",
            "experiment_analysis_plan_revisions",
            deferrable=True,
            initially="DEFERRED",
        ),
        _scope_fk("fk_analysis_plan_effects_capture", "capture_id", "experiment_effects_captures"),
    )

    plan_revision_id: Mapped[UUID] = mapped_column(primary_key=True)
    response_id: Mapped[UUID] = mapped_column(primary_key=True)
    experiment_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    capture_id: Mapped[UUID]


class ExperimentConfirmation(Base):
    """One prediction committed before binding its independent validation unit."""

    __tablename__ = "experiment_confirmations"
    __table_args__ = (
        _scope_fk("fk_confirmation_unit", "unit_id", "experiment_design_units"),
        _scope_fk("fk_confirmation_plan", "plan_revision_id", "experiment_analysis_plan_revisions"),
        _scope_fk(
            "fk_confirmation_change",
            "change_id",
            "experiment_changes",
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ("spec_version_id", "response_id", *_SCOPE),
            [f"experiment_response_spec_versions.{key}" for key in ("id", "response_id", *_SCOPE)],
            name="fk_confirmation_spec",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "experiment_id", "workspace_id", "change_id", name="uq_confirmation_change"
        ),
    )

    unit_id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID]
    experiment_id: Mapped[UUID]
    plan_revision_id: Mapped[UUID]
    change_id: Mapped[UUID]
    response_id: Mapped[UUID]
    spec_version_id: Mapped[UUID]
    payload: Mapped[str] = mapped_column(Text)
