"""Resolve scale-descriptor evidence from the run's curated channels and declarations."""

from collections.abc import Sequence
from math import inf

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.gas_references import GAS_REFERENCES, KELVIN_AT_ZERO_CELSIUS, GasReference
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import MeasurementType, Run, RunVolumeSource, Unit, Vessel
from app.models.run_gas import RunGasSource
from app.schemas.auth import Principal
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.vessels import RunScaleDescriptors, ScaleInput
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.off_gas_rates import ValueAt
from app.services.run_gas_series import channel_reader, working_volume_reader
from app.services.scale_descriptors import VesselGeometry, derive_scale_descriptors
from app.services.unit_conversion import (
    ConversionOverflowError,
    normalize_value,
    units_share_dimension,
)

_AGITATION = "agitation"
_AIRFLOW = "airflow_lpm"
_TEMPERATURE = "temperature"
_GAS_BASIS = {reference.symbol: reference for reference in GAS_REFERENCES}


def _latest(
    db: Session,
    channels: Sequence[ChannelSeries],
    code: str,
) -> tuple[ScaleInput, Unit, Unit] | None:
    candidates = [
        channel
        for channel in channels
        if channel.identity.variable_name == code and channel.eligible and channel.plottable_count
    ]
    if len({channel.identity.acquisition.id for channel in candidates}) != 1:
        return None
    points = []
    for channel in candidates:
        values = channel.points.value
        usable = channel.points.plottable & np.isfinite(values) & (values >= 0)
        points.extend((channel, int(position)) for position in np.flatnonzero(usable)[-2:])
    if not points:
        return None
    latest = max(channel.points.time_hours[pos] for channel, pos in points)
    matching = [
        (channel, pos) for channel, pos in points if channel.points.time_hours[pos] == latest
    ]
    if len(matching) != 1:
        return None
    ((channel, pos),) = matching
    unit_id = channel.identity.unit_id
    native = db.get(Unit, unit_id) if unit_id is not None else None
    if native is None:
        return None
    source_id = channel.points.sources[int(channel.points.source[pos])].source_unit_id
    source = db.get(Unit, source_id) if source_id is not None else None
    return (
        ScaleInput(
            value=float(channel.points.value[pos]),
            unit=native.symbol,
            source=code,
            acquisition_id=channel.identity.acquisition.id,
            time_hours=float(latest),
        ),
        native,
        source or native,
    )


def _convert(reading: ScaleInput, native: Unit, target: Unit) -> ScaleInput | None:
    if not units_share_dimension(native, target):
        return None
    try:
        value = normalize_value(reading.value, native, target)
    except ConversionOverflowError:
        return None
    return reading.model_copy(update={"value": value, "unit": target.symbol})


def _agitation(db: Session, channels: Sequence[ChannelSeries]) -> ScaleInput | None:
    point = _latest(db, channels, _AGITATION)
    if point is None:
        return None
    reading, native, _ = point
    if native.symbol == "RPM":
        return reading
    target = db.scalar(select(Unit).where(Unit.symbol == "RPM"))
    return None if target is None else _convert(reading, native, target)


def _temperature(
    db: Session, channels: Sequence[ChannelSeries], time_hours: float
) -> ScaleInput | None:
    readings = [
        channel
        for channel in channels
        if channel.eligible and channel.identity.variable_name == _TEMPERATURE
    ]
    at = channel_reader(db, readings, _TEMPERATURE, "C")
    if at is None or (celsius := at(time_hours)) is None:
        return None
    kelvin = celsius + float(KELVIN_AT_ZERO_CELSIUS)
    if not 0 < kelvin < inf:
        return None
    return ScaleInput(
        value=kelvin,
        unit="K",
        source=_TEMPERATURE,
        acquisition_id=readings[0].identity.acquisition.id,
        time_hours=time_hours,
    )


def _airflow(
    db: Session, channels: Sequence[ChannelSeries]
) -> tuple[ScaleInput, GasReference] | None:
    point = _latest(db, channels, _AIRFLOW)
    if point is None:
        return None
    reading, native, source = point
    basis = source if source.symbol in _GAS_BASIS else native
    reference = _GAS_BASIS.get(basis.symbol)
    if reference is None:
        return None
    at_basis = _convert(reading, native, basis)
    if at_basis is None:
        return None
    value = at_basis.value / 60 if reference.per == "h" else at_basis.value
    return (
        reading.model_copy(update={"value": value, "unit": "L/min", "reference": basis.symbol}),
        reference,
    )


def _positive_at(at: ValueAt | None, time: float | None) -> float | None:
    value = at(time) if at is not None and time is not None else None
    return value if value is not None and 0 < value < inf else None


def _volume_input(
    at: ValueAt | None,
    time: float | None,
    source: RunVolumeSource | None,
    fixed: float | None,
) -> ScaleInput | None:
    if (value := _positive_at(at, time)) is None:
        return None
    return ScaleInput(
        value=value,
        unit="L",
        time_hours=time,
        source="gas_source_fixed_volume" if fixed is not None else "volume_source",
        reference=str(source.id) if source is not None and fixed is None else None,
    )


def _geometry(vessel: Vessel) -> VesselGeometry:
    number = None
    if vessel.power_number is not None and vessel.power_number_origin is not None:
        number = ScaleInput(
            value=vessel.power_number,
            unit="1",
            source=vessel.power_number_origin,
            reference=vessel.power_number_reference,
        )
    return VesselGeometry(
        impeller_diameter=ScaleInput(value=vessel.impeller_diameter_m, unit="m", source="vessel"),
        tank_diameter=ScaleInput(value=vessel.tank_diameter_m, unit="m", source="vessel"),
        power_number=number,
    )


def read_scale_descriptors(
    db: Session, actor: Principal, run: Run, *, gas_source: RunGasSource | None
) -> RunScaleDescriptors:
    """Read one bounded set of descriptor values in the run detail snapshot."""
    if run.vessel_id is None:
        return derive_scale_descriptors(None)
    codes = {_AGITATION, _AIRFLOW, _TEMPERATURE}
    fixed = (
        None
        if gas_source is None
        else RunGasSourceDeclare.model_validate(gas_source.declaration).volume_l
    )
    source = None
    if fixed is None:
        source = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run.id))
    if source is not None and source.gas_and_evaporation == "not_counted":
        source = None
    if source is not None:
        metric_ids = [source.metric_id]
        if source.source == "weight_over_density" and source.density_metric_id is not None:
            metric_ids.append(source.density_metric_id)
        codes.update(
            db.scalars(select(MeasurementType.code).where(MeasurementType.id.in_(metric_ids)))
        )
    readings = read_channel_series(
        db,
        actor,
        run_ids=(run.id,),
        metric_codes=sorted(codes),
        qualities=DEFAULT_QUALITY_FILTER,
    ).series
    vessel = db.get_one(Vessel, run.vessel_id)
    agitation = _agitation(db, readings)
    airflow = _airflow(db, readings)
    at = working_volume_reader(db, source, fixed, readings)
    agitation_hour = agitation.time_hours if agitation is not None else None
    airflow_hour = airflow[0].time_hours if airflow is not None else None
    return derive_scale_descriptors(
        _geometry(vessel),
        agitation=agitation,
        airflow=airflow,
        temperature=_temperature(db, readings, airflow_hour) if airflow_hour is not None else None,
        volume_at_agitation=_volume_input(at, agitation_hour, source, fixed),
        volume_at_airflow=_volume_input(at, airflow_hour, source, fixed),
    )
