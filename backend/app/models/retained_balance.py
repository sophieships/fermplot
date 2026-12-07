"""Same-run acquisition pins for retained balance input manifests."""

from uuid import UUID

from sqlalchemy import ForeignKeyConstraint, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ScientificManifestAcquisition(Base):
    """Pin the acquisition selected for one input of a retained balance manifest.

    Attributes:
        manifest_id: Manifest that resolved the input.
        input_key: Named input of the effective balance spec.
        acquisition_id: Selected acquisition for this input.
        workspace_id: Common workspace of the manifest and acquisition.
        run_id: Common run of the manifest and acquisition.
    """

    __tablename__ = "scientific_manifest_acquisitions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["manifest_id", "workspace_id", "run_id"],
            [
                "scientific_input_manifests.id",
                "scientific_input_manifests.workspace_id",
                "scientific_input_manifests.run_id",
            ],
            name="scientific_manifest_input_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="scientific_manifest_input_acquisition_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_scientific_manifest_input_acquisition", "acquisition_id"),
    )

    manifest_id: Mapped[UUID] = mapped_column(primary_key=True)
    input_key: Mapped[str] = mapped_column(Text, primary_key=True)
    acquisition_id: Mapped[UUID]
    workspace_id: Mapped[UUID]
    run_id: Mapped[UUID]
