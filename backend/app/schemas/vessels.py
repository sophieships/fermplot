"""Workspace vessel records and their contribution to run detail."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from app.core.vessels import ImpellerType, PowerNumberOrigin
from app.schemas.common import (
    Closed,
    CommandReceiptRead,
    FiniteFloat,
    FiniteNumber,
    JsonInteger,
    ResponseModel,
    Revision,
)

_Positive = Annotated[FiniteNumber, Field(gt=0)]
_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
_Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class VesselFields(Closed, ResponseModel):
    """Geometry, evidence and equipment limits entered by a workspace scientist."""

    name: _Name
    total_volume_l: _Positive
    tank_diameter_m: _Positive
    impeller_type: ImpellerType
    impeller_count: Annotated[JsonInteger, Field(ge=1, le=2_147_483_647)]
    impeller_diameter_m: _Positive
    power_number: _Positive | None = None
    power_number_origin: PowerNumberOrigin | None = None
    power_number_reference: _Reference | None = None
    baffle_count: Annotated[JsonInteger, Field(ge=0, le=2_147_483_647)]
    sparger_type: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    max_airflow_l_min: _Positive | None = None
    max_agitation_rpm: _Positive | None = None
    max_head_pressure_kpa: _Positive | None = None

    @model_validator(mode="after")
    def check_power_evidence(self) -> Self:
        """Require the power number, origin and reference to be supplied together."""
        present = {
            value is not None
            for value in (self.power_number, self.power_number_origin, self.power_number_reference)
        }
        if len(present) != 1:
            raise ValueError("Supply the power number, its origin and its reference together.")
        return self


class VesselRead(VesselFields):
    """One record returned by a workspace vessel read."""

    id: UUID
    record_revision: Annotated[Revision, BeforeValidator(str)]
    created_at: datetime


class VesselPage(ResponseModel):
    """A cursor page of a workspace's vessels."""

    items: list[VesselRead]
    next_cursor: str | None


class VesselResult(Closed):
    """The identity and version of a vessel command's result."""

    kind: Literal["vessel"]
    id: UUID
    record_revision: Revision


class VesselReceipt(CommandReceiptRead[VesselResult]):
    """A receipt for a committed vessel command."""


class RunVesselSet(Closed):
    """The vessel to assign, or null to remove the assignment."""

    vessel_id: UUID | None


class ScaleInput(ResponseModel):
    """A value consumed by a descriptor, with its unit and origin."""

    value: FiniteFloat
    unit: str
    source: str
    acquisition_id: UUID | None = None
    time_hours: FiniteFloat | None = None
    reference: str | None = None


ScaleReason = Literal[
    "no_vessel",
    "no_agitation_channel",
    "no_gas_flow_channel",
    "no_power_number",
    "no_working_volume",
    "no_liquid_density",
    "nonfinite_result",
]


class ScaleDescriptor(ResponseModel):
    """A scale descriptor and its inputs, or the reason it is unavailable."""

    value: FiniteFloat | None = None
    unit: str
    reason: ScaleReason | None = None
    inputs: dict[str, ScaleInput] = Field(default_factory=dict)


class RunScaleDescriptors(ResponseModel):
    """Ungassed estimates, gas-flow descriptors and the separate reported power reading."""

    power: ScaleDescriptor
    power_per_volume: ScaleDescriptor
    tip_speed: ScaleDescriptor
    vvm: ScaleDescriptor
    superficial_gas_velocity: ScaleDescriptor
    reynolds_number: ScaleDescriptor
    measured_power: ScaleInput | None
