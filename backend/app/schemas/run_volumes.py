"""Request body of a run's volume-source declaration and the declaration as a run reads it."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.common import Closed, FiniteNumber

VolumeSourceName = Literal["measured", "weight_over_density", "controller", "reconstructed"]
VolumeReadingName = Literal["ungassed_volume", "gassed_level"]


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
    source: Annotated[str, StringConstraints(max_length=500)]


DensityDeclaration = Annotated[
    DensityFromSeries | DensityFromValue | DensityFromConstant, Field(discriminator="form")
]


class RunVolumeSourceDeclare(Closed):
    """The declared source of a run's working volume.

    Attributes:
        metric_id: Metric whose channel on the run holds the volume, or for
            ``weight_over_density`` the broth mass.
        reading: What a ``measured`` probe reads; only a ``measured`` source has one.
        broth_mass_tared: The statement that the broth-mass channel has the empty vessel
            and what hangs on it taken off; ``weight_over_density`` requires it.
        density: The density of ``weight_over_density``; no other source has one.
    """

    source: VolumeSourceName
    metric_id: UUID
    reading: VolumeReadingName | None = None
    broth_mass_tared: bool = False
    density: DensityDeclaration | None = None


class MetricReference(BaseModel):
    """A metric named by a declaration, with the code and name a person reads."""

    id: UUID
    code: str
    name: str


class RunVolumeSourceRead(BaseModel):
    """A run's declared volume source, who declared it and when."""

    source: VolumeSourceName
    metric: MetricReference
    reading: VolumeReadingName | None
    broth_mass_tared: bool
    density: DensityDeclaration | None
    density_metric: MetricReference | None
    actor_name: str
    declared_at: datetime


class RunVolumeSourceResponse(BaseModel):
    """The run's volume-source declaration, null when it declares none."""

    run_id: UUID
    volume_source: RunVolumeSourceRead | None
