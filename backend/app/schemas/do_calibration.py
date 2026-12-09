"""Run-scoped dissolved oxygen calibration declarations."""

from typing import Annotated

from pydantic import Field

from app.core.oxygen_transfer import AIR_OXYGEN_FRACTION
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, FiniteNumber


@choice_bearing()
class DOCalibrationDeclare(Closed):
    """Conditions at the DO probe's 100% reading and optional run head pressure."""

    temperature_c: Annotated[FiniteNumber, NotAChoice("Calibration temperature in °C.")]
    pressure_atm: Annotated[
        FiniteNumber, Field(gt=0), NotAChoice("Absolute calibration pressure in atm.")
    ]
    oxygen_fraction: Annotated[
        FiniteNumber, Field(gt=0, le=1), NotAChoice("Dry oxygen fraction of the calibration gas.")
    ] = AIR_OXYGEN_FRACTION
    head_pressure_atm: Annotated[
        Annotated[FiniteNumber, Field(gt=0)] | None,
        NotAChoice("Absolute run head pressure in atm."),
    ] = None


@choice_bearing()
class DOCalibrationRead(Closed):
    """The calibration declared on the run, when available."""

    calibration: DOCalibrationDeclare | None
