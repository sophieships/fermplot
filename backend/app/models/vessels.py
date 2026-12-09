"""Vessel equipment shared by runs in one workspace."""

from datetime import datetime
from typing import get_args
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.vessels import ImpellerType, PowerNumberOrigin
from app.models.base import Base
from app.models.core import vocabulary_check


class Vessel(Base):
    """One workspace's equipment, geometry, documented power number and limits.

    Attributes:
        workspace_id: Workspace that owns the vessel.
        record_revision: Version of the editable record.
        created_at: Time of creation.
    """

    __tablename__ = "vessels"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_vessels_id_workspace"),
        Index("idx_vessels_workspace_created_id", "workspace_id", "created_at", "id"),
        CheckConstraint(
            vocabulary_check("impeller_type", get_args(ImpellerType)),
            name="chk_vessels_impeller_type",
        ),
        CheckConstraint("impeller_count > 0 AND baffle_count >= 0", name="chk_vessels_counts"),
        CheckConstraint(
            "power_number IS NULL AND power_number_origin IS NULL "
            "AND power_number_reference IS NULL "
            "OR power_number IS NOT NULL AND power_number_origin IS NOT NULL "
            f"AND {vocabulary_check('power_number_origin', get_args(PowerNumberOrigin))} "
            "AND power_number_reference IS NOT NULL AND length(btrim(power_number_reference)) > 0",
            name="chk_vessels_power_evidence",
        ),
        CheckConstraint(
            " AND ".join(
                f"{name} > 0 AND {name} < 'Infinity'::float8"
                for name in (
                    "total_volume_l",
                    "tank_diameter_m",
                    "impeller_diameter_m",
                    "power_number",
                    "max_airflow_l_min",
                    "max_agitation_rpm",
                    "max_head_pressure_kpa",
                )
            ),
            name="chk_vessels_positive_finite",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("uuid_generate_v4()"))
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(255))
    total_volume_l: Mapped[float]
    tank_diameter_m: Mapped[float]
    impeller_type: Mapped[ImpellerType] = mapped_column(String(30))
    impeller_count: Mapped[int]
    impeller_diameter_m: Mapped[float]
    power_number: Mapped[float | None]
    power_number_origin: Mapped[PowerNumberOrigin | None] = mapped_column(String(20))
    power_number_reference: Mapped[str | None] = mapped_column(String(500))
    baffle_count: Mapped[int]
    sparger_type: Mapped[str] = mapped_column(String(100))
    max_airflow_l_min: Mapped[float | None]
    max_agitation_rpm: Mapped[float | None]
    max_head_pressure_kpa: Mapped[float | None]
    record_revision: Mapped[int] = mapped_column(BigInteger, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=text("CURRENT_TIMESTAMP")
    )
