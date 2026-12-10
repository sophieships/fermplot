"""Declarations and series for the off-gas read."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, FiniteNumber
from app.schemas.gas_specs import CompositionGas

GAS_SOURCE_INVALID = "gas_source_invalid"
GAS_SOURCE_MISSING = "gas_source_missing"


@choice_bearing()
class RunGasSourceDeclare(Closed):
    """A run's composition inputs and optional fixed working volume."""

    gas: CompositionGas
    volume_l: Annotated[FiniteNumber, Field(gt=0)] | None = None


class GasPoint(BaseModel):
    """One elapsed-hour reading, with why it is absent or a reported-basis flag."""

    time_hours: Annotated[FiniteNumber, NotAChoice("Elapsed time of the reading.")]
    value: FiniteNumber | None
    reason: str | None = None
    flag: Literal["consistent with a mass basis"] | None = None


class GasSeries(BaseModel):
    """A derived or reported gas quantity on its own elapsed-hour grid."""

    metric: str
    unit: str | None
    origin: Literal["derived", "reported"]
    acquisition_id: UUID | None = None
    points: list[GasPoint]


class RunGasSeriesRead(BaseModel):
    """A run's derived and reported gas series."""

    run_id: UUID
    series: list[GasSeries]
