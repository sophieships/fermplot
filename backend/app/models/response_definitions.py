"""Study response identities and their authoring metadata."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal, get_args

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.response_objective import ResponseObjective
from app.core.response_quantities import ResponseQuantity
from app.models.base import Base
from app.models.core import vocabulary_check


class ExperimentResponseDefinition(Base):
    """Stable identity of one study response; its numerical spec lives in immutable versions.

    The active spec is the highest ``ExperimentResponseSpecVersion.version``. Among an
    experiment's non-retired responses exactly one is primary, enforced at commit. A
    referenced response is retired, never deleted.

    Attributes:
        id: Primary key UUID.
        workspace_id: Workspace of the experiment.
        experiment_id: Owning experiment.
        label: Current label; unique among the experiment's active responses.
        position: Display order within the experiment, from 1.
        objective: ``ResponseObjective`` presentation context.
        target_value: Finite target for the ``target`` objective only.
        range_low: Finite lower bound for ``within_range`` only.
        range_high: Finite upper bound for ``within_range`` only.
        is_primary: Whether this is the experiment's primary response.
        analysis_scale: ``raw`` or ``log``, the scale its effects are fitted on; set at creation.
        quantity: Named quantity fixed at creation, or null.
        retired_at: When the response was retired, else null.
        created_at: Timestamp of creation.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "experiment_response_definitions"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            name="uq_experiment_response_definitions_id_experiment_workspace",
        ),
        UniqueConstraint(
            "id",
            "experiment_id",
            "workspace_id",
            "analysis_scale",
            name="uq_response_definition_scope_scale",
        ),
        CheckConstraint(
            vocabulary_check("objective", ResponseObjective),
            name="chk_experiment_response_definitions_objective",
        ),
        CheckConstraint(
            "char_length(btrim(label)) > 0", name="chk_experiment_response_definitions_label"
        ),
        CheckConstraint("position > 0", name="chk_experiment_response_definitions_position"),
        CheckConstraint(
            "(objective = 'target') = (target_value IS NOT NULL) AND "
            "(objective = 'within_range') = (range_low IS NOT NULL AND range_high IS NOT NULL) "
            "AND (objective = 'within_range' OR (range_low IS NULL AND range_high IS NULL))",
            name="chk_experiment_response_definitions_objective_values",
        ),
        CheckConstraint(
            "(target_value IS NULL OR target_value <> 'NaN'::numeric) AND "
            "(range_low IS NULL OR range_low <> 'NaN'::numeric) AND "
            "(range_high IS NULL OR (range_high <> 'NaN'::numeric AND range_low <= range_high))",
            name="chk_experiment_response_definitions_finite",
        ),
        CheckConstraint(
            "NOT is_primary OR retired_at IS NULL",
            name="chk_experiment_response_definitions_primary_active",
        ),
        CheckConstraint(
            "analysis_scale IN ('raw', 'log')",
            name="chk_experiment_response_definitions_analysis_scale",
        ),
        CheckConstraint(
            vocabulary_check("quantity", get_args(ResponseQuantity)),
            name="chk_experiment_response_definitions_quantity",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="experiment_response_definitions_experiment_id_fkey",
            ondelete="CASCADE",
        ),
        Index(
            "uq_experiment_response_definitions_active_label",
            "experiment_id",
            "label",
            unique=True,
            postgresql_where=text("retired_at IS NULL"),
        ),
        Index(
            "uq_experiment_response_definitions_primary",
            "experiment_id",
            unique=True,
            postgresql_where=text("is_primary AND retired_at IS NULL"),
        ),
        Index(
            "idx_experiment_response_definitions_experiment_position",
            "experiment_id",
            "position",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    objective: Mapped[str] = mapped_column(String(20), nullable=False)
    target_value: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    range_low: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    range_high: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    analysis_scale: Mapped[Literal["raw", "log"]] = mapped_column(
        Text, nullable=False, server_default=text("'raw'")
    )
    quantity: Mapped[ResponseQuantity | None] = mapped_column(Text, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
