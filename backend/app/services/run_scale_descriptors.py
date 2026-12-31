"""Resolve scale-descriptor evidence from the run's curated channels and declarations."""

from collections.abc import Sequence
from math import inf
from uuid import UUID

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.gas_references import GAS_REFERENCES, KELVIN_AT_ZERO_CELSIUS, GasReference
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import (
    MeasurementChannel,
    MeasurementType,
    Run,
    RunVolumeSource,
    Unit,
    Vessel,
)
from app.models.run_gas import RunGasSource
from app.schemas.auth import Principal
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.vessels import RunScaleDescriptors, ScaleInput
from app.services.channel_fetch import ChannelStats, channel_stats
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.off_gas_rates import ValueAt
from app.services.run_gas_series import channel_reader, working_volume_reader
from app.services.scale_descriptors import VesselGeometry, derive_scale_descriptors
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_conversion import (
    ConversionOverflowError,
    normalize_value,
    units_share_dimension,
)

_AGITATION = "agitation"
_AIRFLOW = "airflow_lpm"
_TEMPERATURE = "temperature"
_GAS_BASIS = {reference.symbol: reference for reference in GAS_REFERENCES}


type _Reading = tuple[ScaleInput, Unit, Unit]


def _reading(
    db: Session,
    code: str,
    value: float,
    time: float,
    acquisition: UUID,
    unit_id: UUID | None,
    source_id: UUID | None,
) -> _Reading | None:
    native = db.get(Unit, unit_id) if unit_id is not None else None
    if native is None:
        return None
    source = db.get(Unit, source_id) if source_id is not None else None
    return (
        ScaleInput(
            value=value,
            unit=native.symbol,
            source=code,
            acquisition_id=acquisition,
            time_hours=time,
        ),
        native,
        source or native,
    )


def _latest(
    db: Session,
    channels: Sequence[ChannelSeries],
    code: str,
) -> _Reading | None:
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
    return _reading(
        db,
        code,
        float(channel.points.value[pos]),
        float(latest),
        channel.identity.acquisition.id,
        channel.identity.unit_id,
        channel.points.sources[int(channel.points.source[pos])].source_unit_id,
    )


def _endpoints(
    db: Session, actor: Principal, run_id: UUID, groups: dict[str, list[ChannelStats]]
) -> dict[str, _Reading | None]:
    endpoints: dict[str, _Reading | None] = {}
    pending = []
    for code in (_AGITATION, _AIRFLOW):
        chunks = groups.get(code, [])
        if any(not part.complete or part.eligibility.reviewed for part in chunks):
            pending.append(code)
            continue
        if len({part.channel.acquisition_id for part in chunks}) != 1:
            continue
        latest = max(part.channel.last_time_hours for part in chunks)
        final = [part for part in chunks if part.channel.last_time_hours == latest]
        winner = final[0].channel
        if any(part.channel.min_value is None or part.channel.min_value < 0 for part in final):
            pending.append(code)
        elif sum(part.last_ties for part in final) == 1 and winner.last_value is not None:
            endpoints[code] = _reading(
                db,
                code,
                winner.last_value,
                latest,
                winner.acquisition_id,
                winner.unit_id,
                winner.source_unit_id,
            )
    if pending:
        readings = read_channel_series(
            db, actor, run_ids=(run_id,), metric_codes=pending, qualities=DEFAULT_QUALITY_FILTER
        ).series
        for code in pending:
            endpoints[code] = _latest(db, readings, code)
    return endpoints


def _trace_endpoint(
    chunks: list[ChannelStats], unit: str, hours: set[float]
) -> MeasurementChannel | None:
    if len(chunks) != 1:
        return None
    (part,) = chunks
    if (
        part.complete
        and not part.eligibility.reviewed
        and part.unit == unit
        and part.channel.unit_id is not None
        and hours == {part.channel.last_time_hours}
    ):
        return part.channel
    return None


def _convert(reading: ScaleInput, native: Unit, target: Unit) -> ScaleInput | None:
    if not units_share_dimension(native, target):
        return None
    try:
        value = normalize_value(reading.value, native, target)
    except ConversionOverflowError:
        return None
    return reading.model_copy(update={"value": value, "unit": target.symbol})


def _agitation(db: Session, point: _Reading | None) -> ScaleInput | None:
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
    return _kelvin(celsius, time_hours, readings[0].identity.acquisition.id)


def _kelvin(celsius: float, time_hours: float, acquisition_id: UUID) -> ScaleInput | None:
    kelvin = celsius + float(KELVIN_AT_ZERO_CELSIUS)
    if not 0 < kelvin < inf:
        return None
    return ScaleInput(
        value=kelvin,
        unit="K",
        source=_TEMPERATURE,
        acquisition_id=acquisition_id,
        time_hours=time_hours,
    )


def airflow_basis(native: Unit, source: Unit) -> tuple[Unit, GasReference] | None:
    basis = source if source.symbol in _GAS_BASIS else native
    reference = _GAS_BASIS.get(basis.symbol)
    return (basis, reference) if reference is not None else None


def _airflow(point: _Reading | None) -> tuple[ScaleInput, GasReference] | None:
    if point is None:
        return None
    reading, native, source = point
    resolved = airflow_basis(native, source)
    if resolved is None:
        return None
    basis, reference = resolved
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


def volume_inputs(
    db: Session, run: Run, gas_source: RunGasSource | None
) -> tuple[float | None, RunVolumeSource | None, list[str]]:
    volume_codes: list[str] = []
    fixed = (
        None
        if gas_source is None
        else RunGasSourceDeclare.model_validate(gas_source.declaration).volume_l
    )
    source = None
    if fixed is None:
        source = db.scalar(select(RunVolumeSource).where(RunVolumeSource.run_id == run.id))
    if source is not None and (
        source.gas_and_evaporation == "not_counted" or source.reading == "gassed_level"
    ):
        source = None
    if source is not None:
        metric_ids = [source.metric_id]
        if source.source == "weight_over_density" and source.density_metric_id is not None:
            metric_ids.append(source.density_metric_id)
        volume_codes.extend(
            db.scalars(select(MeasurementType.code).where(MeasurementType.id.in_(metric_ids)))
        )
    return fixed, source, volume_codes


def read_scale_descriptors(
    db: Session, actor: Principal, run: Run, *, gas_source: RunGasSource | None
) -> RunScaleDescriptors:
    """Read one bounded set of descriptor values in the run detail snapshot."""
    if run.vessel_id is None:
        return derive_scale_descriptors(None)
    fixed, source, volume_codes = volume_inputs(db, run, gas_source)
    primary = [_AGITATION, _AIRFLOW]
    _, stats = channel_stats(
        db,
        active_workspace(actor).id,
        [run.id],
        [*primary, _TEMPERATURE, *volume_codes],
        primary,
        unit_evidence_fingerprints(db),
        trace_codes=[_TEMPERATURE, *volume_codes],
    )
    groups = {
        code: [
            part for part in chunks if part.eligibility.reason is None or part.eligibility.reviewed
        ]
        for (_, code), chunks in stats.items()
        if not any(part.import_gap for part in chunks)
    }
    endpoints = _endpoints(db, actor, run.id, groups)
    agitation = _agitation(db, endpoints.get(_AGITATION))
    airflow = _airflow(endpoints.get(_AIRFLOW))
    vessel = db.get_one(Vessel, run.vessel_id)
    agitation_hour = agitation.time_hours if agitation is not None else None
    airflow_hour = airflow[0].time_hours if airflow is not None else None
    hours = {hour for hour in (agitation_hour, airflow_hour) if hour is not None}
    pending = []
    temperature = None
    if airflow_hour is not None and groups.get(_TEMPERATURE, []):
        last = _trace_endpoint(groups[_TEMPERATURE], "C", {airflow_hour})
        if last is not None and last.last_value is not None:
            temperature = _kelvin(last.last_value, airflow_hour, last.acquisition_id)
        else:
            pending.append(_TEMPERATURE)
    volume = None
    if hours and volume_codes:
        if source is not None and source.source != "weight_over_density":
            volume = _trace_endpoint(groups.get(volume_codes[0], []), "L", hours)
        if volume is None:
            pending.extend(code for code in volume_codes if groups.get(code, []))
    readings = ()
    if pending:
        readings = read_channel_series(
            db, actor, run_ids=(run.id,), metric_codes=pending, qualities=DEFAULT_QUALITY_FILTER
        ).series
        if _TEMPERATURE in pending and airflow_hour is not None:
            temperature = _temperature(db, readings, airflow_hour)
    at = (
        (lambda _: volume.last_value)
        if volume is not None
        else working_volume_reader(db, source, fixed, readings)
    )
    return derive_scale_descriptors(
        _geometry(vessel),
        agitation=agitation,
        airflow=airflow,
        temperature=temperature,
        volume_at_agitation=_volume_input(at, agitation_hour, source, fixed),
        volume_at_airflow=_volume_input(at, airflow_hour, source, fixed),
    )
