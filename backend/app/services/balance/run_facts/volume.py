"""Build a run's working volume from its declaration and canonical channels."""

from collections.abc import Mapping
from uuid import UUID

from app.schemas.run_volumes import (
    DensityDeclaration,
    DensityFromConstant,
    DensityFromSeries,
    DensityFromValue,
    EvaporationFromRate,
    EvaporationFromSeries,
    RunVolumeSourceDeclare,
)
from app.services.balance.kernel import (
    ControllerVolume,
    Density,
    DensityConstant,
    DensitySeries,
    DensityValue,
    GasTotals,
    MeasuredVolume,
    ReconstructedVolume,
    Series,
    VolumeReading,
    WeightOverDensity,
    WorkingVolume,
)


def declared_density(
    declaration: DensityDeclaration | None, channels: Mapping[UUID, Series]
) -> Density | None:
    """Resolve an optional density declaration against the run's canonical channels."""
    match declaration:
        case DensityFromSeries(metric_id=metric_id):
            series = channels.get(metric_id)
            return None if series is None else DensitySeries(series)
        case DensityFromValue(g_per_l=g_per_l, start_hours=start, end_hours=end):
            return DensityValue(g_per_l, start, end)
        case DensityFromConstant(g_per_l=g_per_l, source=source):
            return DensityConstant(g_per_l, source)
    return None


def declared_evaporation(
    declaration: RunVolumeSourceDeclare, channels: Mapping[UUID, Series]
) -> Series | float | None:
    """Return declared cumulative grams or the rate in g/h."""
    match declaration.evaporation:
        case EvaporationFromSeries(metric_id=metric_id):
            return channels.get(metric_id)
        case EvaporationFromRate(g_per_h=g_per_h):
            return g_per_h
    return None


def _reconstructed_volume(
    litres: Series,
    declaration: RunVolumeSourceDeclare,
    channels: Mapping[UUID, Series],
    gas_totals: GasTotals | None,
    broth_density: Series | None,
) -> ReconstructedVolume:
    """Pair a rebuilt volume with the cumulative inputs for its correction.

    Raises:
        ValueError: a reconstructed declaration omits its accounting status.
    """
    counted = declaration.gas_and_evaporation
    if counted is None:
        raise ValueError("Reconstructed volume requires a gas and evaporation declaration")
    return ReconstructedVolume(
        litres,
        counted,
        carbon_dioxide_out_g=(
            gas_totals.net_carbon_dioxide_release_g if gas_totals is not None else None
        ),
        oxygen_in_g=gas_totals.net_oxygen_uptake_g if gas_totals is not None else None,
        density=declared_density(declaration.density, channels),
        broth_density=DensitySeries(broth_density) if broth_density is not None else None,
        evaporation=(
            declared_evaporation(declaration, channels)
            if declaration.evaporation is not None
            else 0.0
        ),
    )


def working_volume(
    declaration: RunVolumeSourceDeclare | None,
    channels: Mapping[UUID, Series],
    *,
    gas_totals: GasTotals | None = None,
    broth_density: Series | None = None,
) -> WorkingVolume | None:
    """Return the run's working volume in the form of its declared source.

    ``declaration`` is the stored one (``run_volume_sources.volume_declaration``), and
    ``channels`` holds the run's series by metric id: a volume in litres, a broth mass in
    grams and a density in g/L. A run that declares no source, or that lacks the channel
    its declaration names, has no volume. Weight over density also needs its density
    channel. Reconstructed volume keeps the gas totals and broth density for correction.

    Raises:
        ValueError: a reconstructed declaration omits its accounting status.
    """
    if declaration is None:
        return None
    series = channels.get(declaration.metric_id)
    if series is None:
        return None
    match declaration.source:
        case "measured":
            return MeasuredVolume(series, VolumeReading(declaration.reading))
        case "controller":
            return ControllerVolume(series)
        case "reconstructed":
            return _reconstructed_volume(series, declaration, channels, gas_totals, broth_density)
    density = declared_density(declaration.density, channels)
    return None if density is None else WeightOverDensity(series, density)
