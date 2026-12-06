"""Run-owned liquid recipes and their ordered species and stock lines."""

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.feed_rates import RateBasis
from app.models.base import Base
from app.models.core import Unit
from app.models.metrics import MeasurementType

_DENSITY = (
    "(density_g_per_l IS NULL) = (density_source IS NULL) "
    "AND (density_g_per_l IS NULL OR (density_g_per_l > 0 AND density_g_per_l < 'Infinity'))"
)
_DENSITY_SOURCE = "density_source IS NULL OR length(btrim(density_source)) BETWEEN 1 AND 500"


class RunSolution(Base):
    """A liquid recipe declared on a run, with the basis of its delivery when known.

    Attributes:
        id: Primary key UUID.
        workspace_id: Direct workspace owner, shared with the run.
        run_id: Run that owns the declaration.
        name: Name unique within the run, ignoring case.
        channel_metric_id: Metric whose channel records delivery or bottle weight.
        rate_basis: Stated basis for a feed rate channel.
        density_g_per_l: Declared density of this solution in g/L.
        density_source: Source of the solution's density.
        lot: Optional lab lot text.
        resolution_g: Stated bottle scale resolution in grams.
        bottle_change_hours: Elapsed hours of bottle changes, null when none are stated.
        principal_id: Principal who declared the solution.
        actor_name: That principal's audit name at the declaration.
        declared_at: Instant of the declaration.
        channel: Optional metric named by the declaration.
        lines: Composition in declared order.
        additions: Stated additions in time order.
    """

    __tablename__ = "run_solutions"
    __table_args__ = (
        UniqueConstraint("id", "run_id", name="uq_run_solutions_id_run"),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="run_solutions_run_id_fkey",
            ondelete="CASCADE",
        ),
        Index("uq_run_solutions_run_name", "run_id", text("lower(name)"), unique=True),
        CheckConstraint("length(btrim(name)) > 0", name="chk_run_solutions_name"),
        CheckConstraint(
            "rate_basis IS NULL OR (channel_metric_id IS NOT NULL "
            "AND rate_basis IN ('vessel', 'current_volume', 'initial_volume'))",
            name="chk_run_solutions_rate_basis",
        ),
        CheckConstraint(_DENSITY, name="chk_run_solutions_density"),
        CheckConstraint(_DENSITY_SOURCE, name="chk_run_solutions_density_source"),
        CheckConstraint("lot IS NULL OR length(btrim(lot)) > 0", name="chk_run_solutions_lot"),
        CheckConstraint(
            "resolution_g IS NULL OR (resolution_g > 0 AND resolution_g < 'Infinity')",
            name="chk_run_solutions_resolution",
        ),
        CheckConstraint(
            "bottle_change_hours IS NULL OR (resolution_g IS NOT NULL "
            "AND array_ndims(bottle_change_hours) = 1 "
            "AND cardinality(bottle_change_hours) BETWEEN 1 AND 500 "
            "AND array_position(bottle_change_hours, NULL) IS NULL "
            "AND NOT ('Infinity'::float8 = ANY(bottle_change_hours) "
            "OR '-Infinity'::float8 = ANY(bottle_change_hours) "
            "OR 'NaN'::float8 = ANY(bottle_change_hours)))",
            name="chk_run_solutions_bottle_changes",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(200))
    channel_metric_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("measurement_types.id"))
    rate_basis: Mapped[RateBasis | None] = mapped_column(String(20))
    density_g_per_l: Mapped[float | None] = mapped_column(Float)
    density_source: Mapped[str | None] = mapped_column(Text)
    lot: Mapped[str | None] = mapped_column(String(200))
    resolution_g: Mapped[float | None] = mapped_column(Float)
    bottle_change_hours: Mapped[list[float] | None] = mapped_column(ARRAY(Float))
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    actor_name: Mapped[str] = mapped_column(String(255))
    declared_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True))
    channel: Mapped[MeasurementType | None] = relationship()
    lines: Mapped[list["RunSolutionLine"]] = relationship(
        foreign_keys="[RunSolutionLine.solution_id, RunSolutionLine.run_id]",
        order_by="RunSolutionLine.position",
        passive_deletes="all",
    )
    additions: Mapped[list["RunSolutionAddition"]] = relationship(
        foreign_keys="[RunSolutionAddition.solution_id, RunSolutionAddition.run_id]",
        order_by="(RunSolutionAddition.time_hours, RunSolutionAddition.declared_at, "
        "RunSolutionAddition.id)",
        passive_deletes="all",
    )


class RunSolutionLine(Base):
    """One ordered strength or stock dose in the composition of a run's solution.

    Attributes:
        id: Primary key UUID.
        solution_id: Containing solution.
        run_id: Run to which the containing solution and any nested stock belong.
        position: Zero-based order within the recipe.
        species_code: Catalog species or ingredient on a species line.
        nested_solution_id: Stock on a stock-dose line.
        value: Stated strength or dose.
        unit_id: Unit of the stated strength or dose.
        used_by_cells: Run-specific answer for a species or ingredient.
        density_g_per_l: Density in g/L of the ingredient on a volume-fraction line.
        density_source: Source of the ingredient's density.
        unit: Catalog unit named by the line.
    """

    __tablename__ = "run_solution_lines"
    __table_args__ = (
        UniqueConstraint("solution_id", "position", name="uq_run_solution_lines_position"),
        ForeignKeyConstraint(
            ["solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_lines_solution_id_fkey",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["nested_solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_lines_nested_solution_id_fkey",
            ondelete="NO ACTION",
        ),
        CheckConstraint("position >= 0", name="chk_run_solution_lines_position"),
        CheckConstraint("value >= 0 AND value < 'Infinity'", name="chk_run_solution_lines_value"),
        CheckConstraint(
            "used_by_cells IS NULL OR "
            "(species_code IS NOT NULL AND used_by_cells IN ('yes', 'no'))",
            name="chk_run_solution_lines_usage",
        ),
        CheckConstraint(
            f"({_DENSITY}) AND (density_g_per_l IS NULL OR species_code IS NOT NULL)",
            name="chk_run_solution_lines_density",
        ),
        CheckConstraint(_DENSITY_SOURCE, name="chk_run_solution_lines_density_source"),
        CheckConstraint(
            "(species_code IS NULL) <> (nested_solution_id IS NULL)",
            name="chk_run_solution_lines_target",
        ),
        CheckConstraint(
            "nested_solution_id IS NULL OR nested_solution_id <> solution_id",
            name="chk_run_solution_lines_not_itself",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    solution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    position: Mapped[int] = mapped_column(SmallInteger)
    species_code: Mapped[str | None] = mapped_column(String(50), ForeignKey("species.code"))
    nested_solution_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    value: Mapped[float] = mapped_column(Float)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"))
    used_by_cells: Mapped[Literal["yes", "no"] | None] = mapped_column(String(3))
    density_g_per_l: Mapped[float | None] = mapped_column(Float)
    density_source: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[Unit] = relationship()


class RunSolutionAddition(Base):
    """An amount of a run's solution put into the vessel at a stated elapsed hour.

    Attributes:
        id: Primary key UUID.
        solution_id: Solution added to the vessel.
        run_id: Run that owns the solution.
        time_hours: Elapsed hour of the addition as stated.
        kind: Initial charge or delivery during the run.
        amount: Positive amount in the stated unit.
        unit_id: Catalog unit of the amount.
        principal_id: Principal who declared the addition.
        actor_name: That principal's audit name at the declaration.
        declared_at: Instant of the declaration.
        unit: Catalog unit named by the addition.
    """

    __tablename__ = "run_solution_additions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["solution_id", "run_id"],
            ["run_solutions.id", "run_solutions.run_id"],
            name="run_solution_additions_solution_id_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "time_hours > '-Infinity' AND time_hours < 'Infinity'",
            name="chk_run_solution_additions_time",
        ),
        CheckConstraint(
            "amount > 0 AND amount < 'Infinity'", name="chk_run_solution_additions_amount"
        ),
        CheckConstraint(
            "kind IN ('initial_charge', 'addition')", name="chk_run_solution_additions_kind"
        ),
        Index("ix_run_solution_additions_solution_time", "solution_id", "time_hours"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    solution_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    time_hours: Mapped[float] = mapped_column(Float)
    kind: Mapped[Literal["initial_charge", "addition"]] = mapped_column(String(14))
    amount: Mapped[float] = mapped_column(Float)
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"))
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    actor_name: Mapped[str] = mapped_column(String(255))
    declared_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True))
    unit: Mapped[Unit] = relationship()
