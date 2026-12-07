"""Immutable per-input metric references of stored balance response specifications."""

from uuid import UUID

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ExperimentResponseSpecMetric(Base):
    """Pin a catalog metric for one input of an immutable balance response version.

    Attributes:
        spec_version_id: Response specification version that declares the input.
        workspace_id: Workspace of that specification version.
        input_key: Evaluator key of the role, entry, solution or gas input.
        metric_id: Global catalog identity that the input references.
    """

    __tablename__ = "experiment_response_spec_metrics"
    __table_args__ = (
        ForeignKeyConstraint(
            ["spec_version_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="response_spec_metric_version_fkey",
            ondelete="CASCADE",
        ),
        Index("idx_response_spec_metrics_metric", "metric_id"),
    )

    spec_version_id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID]
    input_key: Mapped[str] = mapped_column(Text, primary_key=True)
    metric_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "measurement_types.id", name="response_spec_metric_metric_fkey", ondelete="RESTRICT"
        )
    )
