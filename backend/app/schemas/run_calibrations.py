"""Declare and read a run's optical density calibrations."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from app.schemas.common import Closed, FiniteNumber
from app.schemas.run_volumes import MetricReference


class RunCalibrationDeclare(Closed):
    """Factor for the named metric and a note stating where it comes from."""

    g_per_l_per_unit: FiniteNumber
    note: Annotated[str, StringConstraints(max_length=500)]


class RunCalibrationRead(BaseModel):
    """A run's stored calibration and the person and instant that declared it."""

    id: UUID
    metric: MetricReference
    g_per_l_per_unit: float
    note: str
    actor_name: str
    declared_at: datetime


class RunCalibrationsResponse(BaseModel):
    """Calibrations for one run in metric code order."""

    calibrations: list[RunCalibrationRead]
