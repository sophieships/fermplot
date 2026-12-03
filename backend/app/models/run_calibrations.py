"""Declared conversions from optical density to dry cell weight on a run."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunCalibration(Base):
    """The factor declared for one optical density metric on a run.

    Attributes:
        id: Primary key UUID assigned by the declare command.
        workspace_id: Direct workspace owner, matching the run's.
        run_id: Run for which the factor was declared.
        metric_id: Optical density metric to which the factor applies.
        g_per_l_per_unit: Grams of dry cell weight per liter of broth per metric unit.
        note: Source of the factor as entered by the declarer.
        principal_id: Principal who declared the factor.
        actor_name: The principal's audit name at the time of declaration.
        declared_at: Instant of the declaration.
    """

    __tablename__ = "run_calibrations"
    __table_args__ = (
        UniqueConstraint("run_id", "metric_id", name="uq_run_calibrations_run_metric"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_calibrations_run_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "g_per_l_per_unit > 0 AND g_per_l_per_unit < 'Infinity'",
            name="chk_run_calibrations_factor",
        ),
        CheckConstraint("length(btrim(note)) BETWEEN 1 AND 500", name="chk_run_calibrations_note"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    run_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    metric_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False
    )
    g_per_l_per_unit: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    principal_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
