"""Read the curated inputs and controller channels of a run's gas series."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import isfinite
from uuid import UUID

import numpy as np
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.gas_references import ADMITTED_MOLAR_FLOW_SYMBOLS, MOLAR_FLOW_ROOT
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import MeasurementType, RunVolumeSource, Unit
from app.schemas.auth import Principal
from app.schemas.gas_specs import GAS_INPUT_UNITS, CompositionGas, gas_inputs
from app.schemas.run_gas import GasPoint, GasSeries, RunGasSeriesRead
from app.schemas.run_volumes import (
    DensityDeclaration,
    DensityFromConstant,
    DensityFromSeries,
    DensityFromValue,
)
from app.schemas.scientific_specs import SpecInput
from app.services.channel_decimation import GAP_FACTOR, median_positive_interval
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.off_gas_rates import (
    ValueAt,
    derived_gas_series,
    oxygen_transfer_series,
    reported_mass_basis,
)
from app.services.reactor_gas import composition_rates
from app.services.reactor_gas_record import CompositionRate
from app.services.reactor_record import Series
from app.services.reactor_refusals import Refusal as ReactorRefusal
from app.services.run_calibrations import do_calibration
from app.services.run_commands import visible_run
from app.services.run_gas_sources import (
    acquisition_for,
    gas_identities,
    invalid_source,
    read_gas_source,
)
from app.services.run_volume_sources import volume_declaration
from app.services.scientific_catalog import gas_fraction_factor
from app.services.scientific_gas import resolve_composition, unused_gas_inputs
from app.services.unit_conversion import normalize_value, units_share_dimension

_REPORTED = frozenset(
    {
        ("volumetric_consumption_rate", "oxygen"),
        ("volumetric_evolution_rate", "carbon_dioxide"),
        ("vessel_consumption_rate", "oxygen"),
        ("vessel_evolution_rate", "carbon_dioxide"),
        ("cumulative_net_gas_exchange", "oxygen"),
        ("cumulative_net_gas_exchange", "carbon_dioxide"),
    }
)


@dataclass(frozen=True)
class _Trace:
    times: list[float]
    values: list[float | None]
    breaks: frozenset[float]

    @classmethod
    def build(cls, times: list[float], values: list[float | None]) -> "_Trace":
        median = median_positive_interval(np.asarray(times))
        breaks = frozenset(
            right
            for left, right in pairwise(times)
            if median is not None and right - left > GAP_FACTOR * median
        )
        return cls(times, values, breaks)

    def at(self, time: float) -> float | None:
        right = bisect_left(self.times, time)
        if right < len(self.times) and self.times[right] == time:
            return self.values[right]
        if right == 0 or right == len(self.times) or self.times[right] in self.breaks:
            return None
        start, end = self.values[right - 1], self.values[right]
        if start is None or end is None:
            return None
        left_time, right_time = self.times[right - 1], self.times[right]
        return start + (end - start) * ((time - left_time) / (right_time - left_time))

    def interval(self, start: float, end: float) -> tuple[float, float] | None:
        start_value, end_value = self.at(start), self.at(end)
        if start_value is None or end_value is None:
            return None
        left, right = bisect_right(self.times, start), bisect_right(self.times, end)
        if any(self.values[i] is None or self.times[i] in self.breaks for i in range(left, right)):
            return None
        return end_value, (end_value - start_value) / (end - start)


def _raw_values(series: ChannelSeries) -> list[float | None]:
    return [
        float(value) if plottable else None
        for value, plottable in zip(series.points.value, series.points.plottable, strict=True)
    ]


def _trace(db: Session, channels: Sequence[ChannelSeries], target_symbol: str) -> _Trace | None:
    if len({item.identity.acquisition.id for item in channels}) != 1:
        return None
    target = db.scalar(select(Unit).where(Unit.symbol == target_symbol))
    if target is None:
        return None
    points = []
    for channel in channels:
        unit_id = channel.identity.unit_id
        unit = db.get(Unit, unit_id) if unit_id is not None else None
        if unit is None:
            return None
        factor = gas_fraction_factor(unit, target)
        if factor is None and not units_share_dimension(unit, target):
            return None
        if target_symbol == MOLAR_FLOW_ROOT and unit.symbol not in ADMITTED_MOLAR_FLOW_SYMBOLS:
            return None
        for time, reading in zip(
            channel.points.time_hours.tolist(), _raw_values(channel), strict=True
        ):
            points.append((time, normalize_value(reading, unit, target, root_factor=factor)))
    points.sort(key=lambda point: point[0])
    times = [time for time, _ in points]
    if len(times) != len(set(times)):
        return None
    return _Trace.build(times, [value for _, value in points])


def channel_reader(
    db: Session, series: Sequence[ChannelSeries], metric: UUID | str, symbol: str
) -> ValueAt | None:
    """Read one eligible acquisition in the requested unit, within its observed times."""
    candidates = [
        item
        for item in series
        if item.eligible
        and metric in (item.identity.measurement_type_id, item.identity.variable_name)
    ]
    trace = _trace(db, candidates, symbol)
    return None if trace is None else trace.at


def declared_density_reader(
    db: Session, series: Sequence[ChannelSeries], declaration: DensityDeclaration | None
) -> ValueAt | None:
    """Return the declared density in grams per liter at an elapsed hour."""
    match declaration:
        case DensityFromSeries(metric_id=metric_id):
            return channel_reader(db, series, metric_id, "g/L")
        case DensityFromConstant(g_per_l=value):
            return _constant(value)
        case DensityFromValue(g_per_l=value, start_hours=start, end_hours=end):
            return lambda time: value if start <= time <= end else None
    return None


def working_volume_reader(
    db: Session,
    source: RunVolumeSource | None,
    fixed: float | None,
    series: Sequence[ChannelSeries],
) -> ValueAt | None:
    """Read the declared volume in liters without extrapolating beyond the readings."""
    if fixed is not None:
        return _constant(fixed)
    if source is None:
        return None
    declared = volume_declaration(source)
    if declared.reading == "gassed_level":
        return None
    if declared.source != "weight_over_density":
        return channel_reader(db, series, declared.metric_id, "L")
    mass = channel_reader(db, series, declared.metric_id, "g")
    density = declared_density_reader(db, series, declared.density)

    if mass is None or density is None:
        return None

    def liters_at(time: float) -> float | None:
        grams, grams_per_liter = mass(time), density(time)
        if grams is None or grams_per_liter is None or grams_per_liter <= 0:
            return None
        liters = grams / grams_per_liter
        return liters if isfinite(liters) else None

    return liters_at


def _reported(series: ChannelSeries, derived_rq: _Trace) -> GasSeries:
    identity = series.identity
    points = []
    for time, value in zip(series.points.time_hours.tolist(), _raw_values(series), strict=True):
        flag = None
        if (
            identity.variable_name == "rq"
            and identity.unit in ("mol/mol", "1")
            and value is not None
            and reported_mass_basis(value, derived_rq.at(time))
        ):
            flag = "consistent with a mass basis"
        points.append(
            GasPoint(
                time_hours=time,
                value=value,
                flag=flag,
                reason="source_unavailable" if value is None else None,
            )
        )
    return GasSeries(
        metric=identity.variable_name,
        unit=identity.unit,
        origin="reported",
        acquisition_id=identity.acquisition.id,
        points=points,
    )


def _composition_rates(
    db: Session,
    run_id: UUID,
    gas: CompositionGas,
    channels: Sequence[ChannelSeries],
    metrics: dict[UUID, MeasurementType],
) -> tuple[_Trace, list[CompositionRate | ReactorRefusal | None], list[float | None]]:
    given = gas_inputs(gas)
    identities = gas_identities(
        db,
        gas,
        {
            key: metrics[key]
            for key in {item.spec_input.metric_id for item in given.values()}
            if key in metrics
        },
    )
    unused = unused_gas_inputs(gas)

    def read(field: str, given: SpecInput) -> _Trace | None:
        acquisition = acquisition_for(given, field, run_id)
        matches = [
            channel
            for channel in channels
            if channel.identity.measurement_type_id == given.metric_id
            and (acquisition is None or channel.identity.acquisition.id == acquisition)
            and channel.eligible
        ]
        kind = identities[given.metric_id].quantity_kind
        return _trace(db, matches, GAS_INPUT_UNITS[kind or ""])

    traces = {}
    series = {}
    for field, item in given.items():
        if field in unused:
            continue
        trace = read(field, item.spec_input)
        if trace is None:
            raise invalid_source(
                field,
                "Expected one eligible acquisition with compatible units and distinct times.",
            )
        traces[field] = trace
        series[field] = Series.from_points(
            (time, value)
            for time, value in zip(trace.times, trace.values, strict=True)
            if value is not None
        )

    outlet = traces["gas.outlet.oxygen"]
    blocked = {
        time
        for time in outlet.times
        if any(
            trace.times and trace.times[0] <= time <= trace.times[-1] and trace.at(time) is None
            for trace in traces.values()
        )
    }
    inlets, out = resolve_composition(gas, series, identities)
    calculated = iter(
        composition_rates(inlets, out, [time for time in outlet.times if time not in blocked])
    )
    rates = [None if time in blocked else next(calculated) for time in outlet.times]
    if gas.outlet.fraction_basis == "dry":
        return outlet, rates, outlet.values
    water = traces.get("gas.outlet.water")
    if water is None and gas.outlet.water is not None:
        water = read("gas.outlet.water", gas.outlet.water)
    return outlet, rates, _dry_oxygen(outlet, water)


def _dry_oxygen(outlet: _Trace, water: _Trace | None) -> list[float | None]:
    dry = []
    for time, oxygen in zip(outlet.times, outlet.values, strict=True):
        wet_water = None if water is None else water.at(time)
        dry.append(
            oxygen / (1 - wet_water)
            if oxygen is not None
            and wet_water is not None
            and 0 <= wet_water < 1
            and 0 <= oxygen <= 1 - wet_water
            else None
        )
    return dry


def _constant(value: float) -> ValueAt:
    return lambda _: value


def read_gas_series(db: Session, actor: Principal, run_id: UUID) -> RunGasSeriesRead:
    """Derive gas series and return eligible native controller series on the same snapshot."""
    workspace_id = active_workspace(actor).id
    declaration = read_gas_source(db, workspace_id, run_id)
    calibration = do_calibration(visible_run(db, workspace_id, run_id))
    volume = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run_id))
    metric_ids = {item.spec_input.metric_id for item in gas_inputs(declaration.gas).values()}
    if volume is not None and declaration.volume_l is None:
        metric_ids.add(volume.metric_id)
        if volume.density_metric_id is not None:
            metric_ids.add(volume.density_metric_id)

    metrics = {
        metric.id: metric
        for metric in db.scalars(
            select(MeasurementType).where(
                or_(
                    MeasurementType.id.in_(metric_ids),
                    MeasurementType.code == "rq",
                    MeasurementType.quantity_kind.in_({kind for kind, _ in _REPORTED}),
                )
            )
        )
    }
    reported = {
        metric.code
        for metric in metrics.values()
        if metric.code == "rq" or (metric.quantity_kind, metric.species) in _REPORTED
    }
    codes = reported | {metric.code for metric in metrics.values() if metric.id in metric_ids}
    if calibration is not None:
        codes.add("do")
    channels = read_channel_series(
        db,
        actor,
        run_ids=(run_id,),
        metric_codes=sorted(codes),
        qualities=DEFAULT_QUALITY_FILTER,
    ).series
    outlet, rates, dry_outlet = _composition_rates(db, run_id, declaration.gas, channels, metrics)
    derived = derived_gas_series(
        outlet.times,
        rates,
        working_volume_reader(db, volume, declaration.volume_l, channels),
        outlet.breaks,
    )
    quotient = next(item for item in derived if item.metric == "rq")
    rq = _Trace.build(outlet.times, [point.value for point in quotient.points])
    our = next((item.points for item in derived if item.metric == "our"), None)
    do = _trace(
        db,
        [item for item in channels if item.identity.variable_name == "do" and item.eligible],
        "%",
    )
    return RunGasSeriesRead(
        run_id=run_id,
        series=[
            *derived,
            *oxygen_transfer_series(
                outlet.times,
                our,
                dry_outlet,
                None if do is None else do.interval,
                calibration,
                outlet.breaks,
            ),
            *(
                _reported(item, rq)
                for item in channels
                if item.identity.variable_name in reported and item.eligible and len(item.points)
            ),
        ],
    )
