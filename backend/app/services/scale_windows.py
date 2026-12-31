"""Time-weighted equipment readings for a declared run window."""

from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.gas_references import KELVIN_AT_ZERO_CELSIUS, STANDARD_ATMOSPHERE_PA
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import Run, SourceClockAlignment, Unit, Vessel
from app.models.run_gas import RunGasSource
from app.schemas.auth import Principal
from app.schemas.vessels import RunScaleRead, ScaleMean, ScaleMetric, ScaleWindow
from app.services import scale_descriptors as formulas
from app.services.bracketed_linear import BracketedArray
from app.services.channel_decimation import GAP_FACTOR, decimate_series, median_positive_interval
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.run_calibrations import do_calibration
from app.services.run_gas_series import working_volume_reader
from app.services.run_scale_descriptors import airflow_basis, volume_inputs
from app.services.scientific_catalog import run_data_catalog_fingerprint
from app.services.unit_conversion import ColumnConversion

type Vector = NDArray[np.float64]
type Repair = Literal["volume", "vessel", "window", "channels"]
_STIR: dict[ScaleMetric, str] = {
    "tip_speed": "Tip speed",
    "power_per_volume": "Ungassed power per volume",
    "reynolds_number": "Reynolds number",
}
_GAS: dict[ScaleMetric, str] = {
    "vvm": "Gas flow per volume",
    "superficial_gas_velocity": "Superficial gas velocity",
}
_UNITS = formulas.derive_scale_descriptors(None)
_GAP = "Gap in readings across this window"
_EDGE = "Readings do not cover both window edges"
_LIMIT = 10_000


def _mean(
    times: Vector,
    window: ScaleWindow,
    cadence: float | None,
    rows: dict[ScaleMetric, ScaleMean],
    incompatible: set[ScaleMetric],
    key: ScaleMetric,
    values: Vector,
    reason: str,
    repair: Repair = "channels",
) -> float | None:
    """Clip the derived trace, retaining only spans supported by the original clock."""
    row = rows[key]
    if key in incompatible:
        row.reason = "Input clocks differ · align the data sources"
        return None
    row.reason, row.repair = reason, repair
    available = np.isfinite(values)
    row.readings = int(available.sum())
    if not row.readings:
        return None
    row.skipped = len(times) - row.readings
    start, end = window.start_hours, window.end_hours
    t, v = times[available], values[available]
    if t[0] > start or t[-1] < end:
        row.reason, row.repair = _EDGE, "window"
        return None
    if cadence is not None and np.any(np.diff(t) > GAP_FACTOR * cadence):
        row.reason, row.repair = _GAP, "window"
        return None
    t = t.copy()
    v[0], v[-1] = np.interp([start, end], t, v)
    t[0], t[-1] = start, end
    mean = float(np.trapezoid(v, t) / (end - start))
    if not np.isfinite(mean):
        row.reason = "Result outside the numerical range"
        return None
    row.value, row.reason, row.repair = mean, None, None
    return float(v.min())


def _unique(channels: Sequence[ChannelSeries], code: str) -> ChannelSeries | None:
    candidates = [c for c in channels if c.identity.variable_name == code]
    if len(candidates) != 1 or not candidates[0].eligible or candidates[0].import_gap:
        return None
    return candidates[0]


def _clock_mismatches(
    db: Session, run: Run, channels: Sequence[ChannelSeries], primary: ChannelSeries
) -> set[str]:
    frame = primary.identity.acquisition.native_origin
    others = [c for c in channels if c.identity.acquisition.native_origin != frame]
    if not others:
        return set()
    aligned = set(
        db.scalars(
            select(SourceClockAlignment.data_source_id).where(SourceClockAlignment.run_id == run.id)
        )
    )

    def linked(channel: ChannelSeries) -> bool:
        origin = channel.identity.acquisition.native_origin
        if origin.kind != "source_relative":
            return run.origin_kind == "declared"
        return origin.data_source_id in aligned

    return {c.identity.variable_name for c in others if not (linked(primary) and linked(c))}


def _convert(values: Vector, native: Unit, target: Unit) -> Vector:
    if native.id == target.id:
        return values
    output = np.full_like(values, np.nan)
    conversion = ColumnConversion(native, target)
    if conversion.compatible:
        keep = np.isfinite(values)
        unique, inverse = np.unique(values[keep], return_inverse=True)
        output[keep] = np.asarray([conversion.convert(v) for v in unique.tolist()])[inverse]
    return output


def _values(db: Session, channel: ChannelSeries, symbol: str) -> Vector:
    points = channel.points
    native = db.get(Unit, channel.identity.unit_id) if channel.identity.unit_id else None
    if native is None:
        return np.full_like(points.value, np.nan)
    values = np.where(points.plottable, points.value, np.nan)
    if native.symbol == symbol:
        return values
    target = db.scalar(select(Unit).where(Unit.symbol == symbol))
    return _convert(values, native, target) if target is not None else np.full_like(values, np.nan)


def _sample(
    db: Session,
    channels: Sequence[ChannelSeries],
    code: str,
    symbol: str,
    times: Vector,
    default: float = np.nan,
) -> Vector:
    channel = _unique(channels, code)
    if channel is None:
        return np.full_like(
            times, np.nan if any(c.identity.variable_name == code for c in channels) else default
        )
    clock = channel.points.time_hours
    values = _values(db, channel, symbol)
    valid = np.isfinite(values)
    if np.any(np.diff(clock) <= 0):
        return np.full_like(times, np.nan)
    trace = BracketedArray.build(clock[valid], values[valid], capped=True)
    return replace(trace, median=median_positive_interval(clock)).at(times)


def _flow(
    db: Session,
    channel: ChannelSeries,
    region: slice,
    temperature: Vector,
    pressure: float | None,
    diameter: float,
    result: RunScaleRead,
) -> tuple[Vector, Vector]:
    points = channel.points
    rates = np.full_like(temperature, np.nan)
    velocities = np.full_like(temperature, np.nan)
    native = db.get(Unit, channel.identity.unit_id) if channel.identity.unit_id else None
    if native is None:
        return rates, velocities
    references = set()
    for index, source in enumerate(points.sources):
        mask = (points.source[region] == index) & points.plottable[region]
        if not mask.any():
            continue
        origin = db.get(Unit, source.source_unit_id) if source.source_unit_id else native
        basis = airflow_basis(native, origin) if origin is not None else None
        if basis is None:
            continue
        unit, reference = basis
        references.add(reference.symbol)
        rates[mask] = _convert(points.value[region][mask], native, unit) / (
            60 if reference.per == "h" else 1
        )
        if pressure is not None:
            velocities[mask] = formulas.gas_velocity(
                rates[mask],
                diameter,
                temperature[mask],
                pressure * STANDARD_ATMOSPHERE_PA,
                reference=reference,
            )
    if references:
        result.assumptions.append("Flow reference · " + ", ".join(sorted(references)))
    if len(references) > 1:
        rates[:] = np.nan
    return rates, velocities


def _channels(
    db: Session, actor: Principal, run: Run, codes: list[str], window: ScaleWindow | None
) -> tuple[ChannelSeries, ...]:
    def read(metrics: list[str], bounds: ScaleWindow | None = None) -> tuple[ChannelSeries, ...]:
        return read_channel_series(
            db,
            actor,
            run_ids=[run.id],
            qualities=DEFAULT_QUALITY_FILTER,
            quality_breaks=True,
            metric_codes=metrics,
            start_hours=bounds.start_hours if bounds else None,
            end_hours=bounds.end_hours if bounds else None,
        ).series

    # Retain the full plot and the two outside brackets for typed edges. Only flagged
    # series need a second read to localize an unreadable clock to this window.
    series = read(
        ["agitation", "airflow_lpm", "temperature", "broth_viscosity", "broth_density", *codes]
    )
    flagged = [c.identity.variable_name for c in series if c.import_gap]
    if flagged and window:
        clear = {c.identity.key for c in read(flagged, window) if not c.import_gap}
        return tuple(replace(c, import_gap=False) if c.identity.key in clear else c for c in series)
    return series


def read_scale_window(
    db: Session, actor: Principal, run: Run, *, catalog_fingerprint: str | None = None
) -> RunScaleRead:
    """Read a visible run's full-resolution window for Analysis, Compare and Excel."""
    fixed, source, codes = volume_inputs(db, run, db.get(RunGasSource, run.id))
    window = ScaleWindow.model_validate(run.scale_window) if run.scale_window is not None else None
    channels = _channels(db, actor, run, codes, window)
    present = {c.identity.variable_name for c in channels}
    stir = _unique(channels, "agitation")
    flow = _unique(channels, "airflow_lpm")
    vessel = db.get(Vessel, run.vessel_id) if run.vessel_id else None
    rpm = _values(db, stir, "RPM") if stir else np.empty(0)
    active = np.empty(0)
    points = []
    valid = np.isfinite(rpm) & (rpm >= 0)
    if stir and valid.any():
        active = stir.points.time_hours[rpm > 0]
        times = stir.points.time_hours[valid]
        speed = rpm[valid]
        keep = decimate_series(times, speed, 400).indices
        points = list(zip(times[keep].tolist(), speed[keep].tolist(), strict=True))
    elif not stir and flow:
        active = flow.points.time_hours[flow.points.plottable]
    result = RunScaleRead(
        data_revision=run.data_revision,
        catalog_fingerprint=catalog_fingerprint or run_data_catalog_fingerprint(db),
        vessel_id=run.vessel_id,
        vessel_name=vessel.name if vessel is not None else None,
        has_channels=bool(present & {"agitation", "airflow_lpm"}),
        window=window,
        suggested=(active[0], active[-1]) if len(active) > 1 and active[0] < active[-1] else None,
        points=points,
        reading_count=int(valid.sum()),
        means=[],
        assumptions=[],
        warning=None,
    )
    if window is None or vessel is None:
        return result
    fixed = window.volume_l or fixed
    volume = working_volume_reader(db, source, fixed, [c for c in channels if not c.import_gap])
    calibration = do_calibration(run)
    atm = window.pressure_atm or (calibration.head_pressure_atm if calibration else None)
    result.assumptions.append(
        "Measured density" if "broth_density" in present else "Water density 1,000 kg/m³"
    )
    if window.viscosity_cp is not None:
        result.assumptions.append(f"Stated viscosity {window.viscosity_cp:g} cP")
    else:
        result.assumptions.append(
            "Measured viscosity" if "broth_viscosity" in present else "Water viscosity 1 cP"
        )
    if atm is not None:
        result.assumptions.append(f"Absolute pressure {atm:g} atm")
    if fixed is not None:
        result.assumptions.append(f"Fixed working volume {fixed:g} L")
    elif source is not None:
        result.assumptions.append("Time-varying working volume")
    if vessel.power_number is not None:
        result.assumptions.append(
            f"Turbulent · Independent impellers × {vessel.impeller_count} · "
            f"Np {vessel.power_number:g} · {vessel.power_number_reference}"
        )
    for code, channel, labels in (("agitation", stir, _STIR), ("airflow_lpm", flow, _GAS)):
        subject = "Agitation" if code == "agitation" else "Airflow"
        rows = {
            k: ScaleMean(
                metric=k,
                label=label,
                unit=getattr(_UNITS, k).unit,
                value=None,
                reason=f"{subject} missing"
                if code not in present
                else f"{subject} is incomplete or ambiguous",
                repair="channels",
                readings=0,
                skipped=0,
            )
            for k, label in labels.items()
        }
        result.means.extend(rows.values())
        if channel is None:
            continue
        trace = channel.points
        clock = trace.time_hours
        if not len(clock):
            continue
        first = max(0, int(clock.searchsorted(window.start_hours, side="right")) - 1)
        last = min(len(clock) - 1, int(clock.searchsorted(window.end_hours)))
        # Keep all ties at the outer brackets, even when an edge is itself a reading.
        region = slice(
            clock.searchsorted(clock[first]), clock.searchsorted(clock[last], side="right")
        )
        times = clock[region]
        cadence = median_positive_interval(clock)
        if np.any(np.diff(times) <= 0) or np.any(trace.value[region][trace.plottable[region]] < 0):
            for row in rows.values():
                row.reason = f"Negative {subject.lower()} or duplicate reading times"
            continue

        off_clock = _clock_mismatches(db, run, channels, channel)
        incompatible: set[ScaleMetric] = set()
        if fixed is None and off_clock.intersection(codes):
            incompatible.update(("power_per_volume", "vvm"))
        if "broth_density" in off_clock:
            incompatible.update(("power_per_volume", "reynolds_number"))
        if window.viscosity_cp is None and "broth_viscosity" in off_clock:
            incompatible.add("reynolds_number")
        if "temperature" in off_clock:
            incompatible.add("superficial_gas_velocity")
        record = partial(_mean, times, window, cadence, rows, incompatible)
        if fixed is not None:
            liters = np.full_like(times, fixed)
        elif volume is not None:
            liters = np.asarray([volume(t) for t in times.tolist()], dtype=float)
        else:
            liters = np.full_like(times, np.nan)
        liters[liters <= 0] = np.nan
        if code == "agitation":
            speed = rpm[region]
            diameter = vessel.impeller_diameter_m
            rho = _sample(db, channels, "broth_density", "g/L", times, 1000.0)
            mu = (
                np.full_like(times, window.viscosity_cp)
                if window.viscosity_cp is not None
                else _sample(db, channels, "broth_viscosity", "cP", times, 1.0)
            )
            rho[rho <= 0] = np.nan
            mu[mu <= 0] = np.nan
            record("tip_speed", formulas.tip_speed(speed, diameter), "Agitation needs a speed unit")
            if vessel.power_number is None:
                rows["power_per_volume"].reason = "Power number missing"
                rows["power_per_volume"].repair = "vessel"
            else:
                watts = formulas.ungassed_power(
                    speed, diameter, vessel.power_number, rho, count=vessel.impeller_count
                )
                if not np.any(np.isfinite(watts)):
                    record("power_per_volume", watts, "Density or speed missing")
                else:
                    record(
                        "power_per_volume",
                        formulas.power_density(watts, liters),
                        "Working volume missing",
                        "volume",
                    )
            minimum = record(
                "reynolds_number",
                formulas.reynolds(speed, diameter, rho, mu / 1000),
                "Density or viscosity missing",
            )
            if minimum is not None and minimum <= _LIMIT:
                result.warning = (
                    f"Minimum Re {minimum:,.0f} · turbulent power assumes Re above 10,000"
                )
            elif minimum is None and rows["power_per_volume"].value is not None:
                result.warning = (
                    "Turbulent power assumption unverified · Reynolds number unavailable"
                )
        else:
            kelvin = _sample(db, channels, "temperature", "C", times) + float(
                KELVIN_AT_ZERO_CELSIUS
            )
            kelvin[kelvin <= 0] = np.nan
            rate, velocity = _flow(db, channel, region, kelvin, atm, vessel.tank_diameter_m, result)
            if not np.any(np.isfinite(rate)):
                record("vvm", rate, "Gas flow needs one stated reference condition")
            else:
                record(
                    "vvm", formulas.gas_per_volume(rate, liters), "Working volume missing", "volume"
                )
            if atm is None:
                rows["superficial_gas_velocity"].reason = "Absolute vessel pressure missing"
                rows["superficial_gas_velocity"].repair = "window"
            else:
                record(
                    "superficial_gas_velocity", velocity, "Temperature or flow reference missing"
                )
    return result
