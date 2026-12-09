"""Request body of a run's volume-source declaration and the declaration as a run reads it."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, FiniteNumber
from app.schemas.data_revision import RunDataRevision

VolumeSourceName = Literal["measured", "weight_over_density", "controller", "reconstructed"]
VolumeReadingName = Literal["ungassed_volume", "gassed_level"]
GasAndEvaporation = Literal["counted", "not_counted"]


class DensityFromSeries(Closed):
    """A measured density: the channel of a density metric on the run, read in g/L."""

    form: Literal["series"]
    metric_id: UUID


class DensityFromValue(Closed):
    """One measured density in g/L, holding from ``start_hours`` to ``end_hours`` inclusive."""

    form: Literal["value"]
    g_per_l: FiniteNumber
    start_hours: FiniteNumber
    end_hours: FiniteNumber


class DensityFromConstant(Closed):
    """A declared density in g/L, with ``source`` saying where the number comes from."""

    form: Literal["constant"]
    g_per_l: FiniteNumber
    source: Annotated[str, StringConstraints(max_length=500), NotAChoice("Cites the density.")]


DensityDeclaration = Annotated[
    DensityFromSeries | DensityFromValue | DensityFromConstant, Field(discriminator="form")
]


class EvaporationFromSeries(Closed):
    """A run channel reporting cumulative evaporated mass in grams."""

    form: Literal["series"]
    metric_id: UUID


class EvaporationFromRate(Closed):
    """A constant evaporation rate in g/h with its source."""

    form: Literal["constant"]
    g_per_h: Annotated[FiniteNumber, Field(ge=0)]
    source: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
        NotAChoice("Cites the evaporation rate."),
    ]


EvaporationDeclaration = Annotated[
    EvaporationFromSeries | EvaporationFromRate, Field(discriminator="form")
]


@choice_bearing()
class RunVolumeSourceDeclare(Closed):
    """The declared source of a run's working volume.

    Attributes:
        metric_id: Metric whose channel on the run holds the volume, or for
            ``weight_over_density`` the broth mass.
        reading: What a ``measured`` probe reads; only a ``measured`` source has one.
        broth_mass_tared: The statement that the broth-mass channel has the empty vessel
            and what hangs on it taken off; ``weight_over_density`` requires it.
        density: Required for weight over density, optional for measured and reconstructed volume.
        gas_and_evaporation: Whether the reconstructed series already counts both terms.
        evaporation: Optional for measured, weight over density and reconstructed volume.
        liquid_fraction: Liquid volume divided by working volume, for supernatant assays.
    """

    source: VolumeSourceName
    metric_id: UUID
    reading: VolumeReadingName | None = None
    broth_mass_tared: bool = False
    density: DensityDeclaration | None = None
    gas_and_evaporation: GasAndEvaporation | None = None
    evaporation: EvaporationDeclaration | None = None
    liquid_fraction: Annotated[FiniteNumber, Field(gt=0, le=1)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class MetricReference(BaseModel):
    """A metric named by a declaration, with the code and name a person reads."""

    id: Annotated[UUID, NotAChoice("Identifies the metric recorded on the run.")]
    code: Annotated[str, NotAChoice("Reports the metric code.")]
    name: Annotated[str, NotAChoice("Reports the metric name.")]


class RunVolumeSourceRead(BaseModel):
    """A run's declared volume source, who declared it and when."""

    source: VolumeSourceName
    metric: MetricReference
    reading: VolumeReadingName | None
    broth_mass_tared: bool
    density: DensityDeclaration | None
    density_metric: MetricReference | None
    gas_and_evaporation: GasAndEvaporation | None
    evaporation: EvaporationDeclaration | None
    evaporation_metric: MetricReference | None
    liquid_fraction: FiniteNumber | None = None
    actor_name: str
    declared_at: datetime


class RunVolumeSourceResponse(RunDataRevision):
    """The run's volume-source declaration and the data revision it was read at."""

    volume_source: RunVolumeSourceRead | None
