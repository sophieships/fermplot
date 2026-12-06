"""A run-owned declaration identifying the sources used in off-gas derivation."""

from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import CheckConstraint, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RunGasSource(Base):
    """One active composition document and optional volume basis per run."""

    __tablename__ = "run_gas_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="fk_run_gas_sources_run",
            ondelete="CASCADE",
        ),
        CheckConstraint("jsonb_typeof(declaration) = 'object'", name="ck_run_gas_sources_object"),
    )

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[UUID] = mapped_column()
    declaration: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
