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
from app.schemas.data_revision import DataRevision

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


class ScaleWindow(Closed):
    start_hours: FiniteNumber
    end_hours: FiniteNumber
    pressure_atm: _Positive | None = None
    viscosity_cp: _Positive | None = None
    volume_l: _Positive | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start_hours >= self.end_hours:
            raise ValueError("End time must be later than start time.")
        return self


class RunVesselSet(Closed):
    """The vessel to assign, or null to remove the assignment."""

    vessel_id: UUID | None
    scale_window: ScaleWindow | None = None

    @model_validator(mode="after")
    def requires_vessel(self) -> Self:
        if self.vessel_id is None and self.scale_window is not None:
            raise ValueError("Choose a vessel for the window.")
        return self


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
    "no_temperature_channel",
    "no_pressure",
    "no_power_number",
    "no_working_volume",
    "nonfinite_result",
]


class ScaleDescriptor(ResponseModel):
    """A scale descriptor and its inputs, or the reason it is unavailable."""

    value: FiniteFloat | None = None
    unit: str
    reason: ScaleReason | None = None
    inputs: dict[str, ScaleInput] = Field(default_factory=dict)


class RunScaleDescriptors(ResponseModel):
    """Ungassed estimates and gas-flow descriptors with their input evidence."""

    power: ScaleDescriptor
    power_per_volume: ScaleDescriptor
    tip_speed: ScaleDescriptor
    vvm: ScaleDescriptor
    superficial_gas_velocity: ScaleDescriptor
    reynolds_number: ScaleDescriptor


type ScaleMetric = Literal[
    "tip_speed", "power_per_volume", "vvm", "superficial_gas_velocity", "reynolds_number"
]


class ScaleMean(ResponseModel):
    metric: ScaleMetric
    label: str
    unit: str
    value: FiniteFloat | None
    reason: str | None
    repair: Literal["volume", "vessel", "window", "channels"] | None
    readings: int
    skipped: int


class RunScaleRead(ResponseModel):
    data_revision: DataRevision
    catalog_fingerprint: str
    vessel_id: UUID | None
    vessel_name: str | None
    has_channels: bool
    window: ScaleWindow | None
    suggested: tuple[FiniteFloat, FiniteFloat] | None
    reading_count: int
    points: list[tuple[FiniteFloat, FiniteFloat]]
    means: list[ScaleMean]
    assumptions: list[str]
    warning: str | None
