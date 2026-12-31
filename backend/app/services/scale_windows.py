"""Time-weighted equipment readings for a declared run window."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from itertools import pairwise
from math import fsum, isfinite

from sqlalchemy.orm import Session

from app.core.gas_references import STANDARD_ATMOSPHERE_PA
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import Run, Unit, Vessel
from app.models.run_gas import RunGasSource
from app.schemas.auth import Principal
from app.schemas.vessels import RunScaleRead, ScaleInput, ScaleMean, ScaleMetric, ScaleWindow
from app.services.balance.kernel import trapezoid_step
from app.services.bracketed_linear import BracketedLinear
from app.services.channel_decimation import GAP_FACTOR, decimate_series, median_positive_interval
from app.services.channel_series import ChannelSeries, read_channel_series
from app.services.run_calibrations import do_calibration
from app.services.run_gas_series import channel_reader, working_volume_reader
from app.services.run_scale_descriptors import (
    _airflow,
    _geometry,
    _kelvin,
    _volume_input,
    volume_inputs,
)
from app.services.scale_descriptors import derive_scale_descriptors

_STIR: dict[ScaleMetric, str] = {
    "tip_speed": "Tip speed",
    "power_per_volume": "Ungassed power per volume",
    "reynolds_number": "Reynolds number",
}
_GAS: dict[ScaleMetric, str] = {
    "vvm": "Gas flow per volume",
    "superficial_gas_velocity": "Superficial gas velocity",
}
_REASONS = {
    "no_agitation_channel": "Agitation needs a speed unit",
    "no_power_number": "Power number missing",
    "no_working_volume": "Working volume missing at a reading",
    "no_temperature_channel": "Temperature missing at a flow reading",
    "no_pressure": "Absolute vessel pressure missing",
    "no_gas_flow_channel": "Gas flow needs a stated reference condition",
    "nonfinite_result": "Result outside the numerical range",
}
_TIME = "Readings do not cover this window"
_LIMIT = 10_000


def _covered_mean(
    times: list[float], values: list[float], window: ScaleWindow
) -> tuple[float, float] | None:
    """Clip the derived trace at both edges before integrating it over elapsed hours."""
    start, end = window.start_hours, window.end_hours
    line = BracketedLinear.build(times, list(values), capped=False)
    left, right = line.at(start), line.at(end)
    if left is None or right is None or line.interval(start, end) is None:
        return None
    pairs = [
        (start, left),
        *((t, v) for t, v in zip(times, values, strict=True) if start < t < end),
        (end, right),
    ]
    mean = fsum(trapezoid_step(b - a, x, y) for (a, x), (b, y) in pairwise(pairs)) / (end - start)
    return mean, min(v for _, v in pairs)


def _unique(channels: Sequence[ChannelSeries], code: str) -> ChannelSeries | None:
    candidates = [c for c in channels if c.identity.variable_name == code]
    if len(candidates) != 1 or not candidates[0].eligible or candidates[0].import_gap:
        return None
    return candidates[0]


def read_scale_window(db: Session, actor: Principal, run: Run) -> RunScaleRead:
    """Resolve a visible run's declaration on the same clocks for Analysis, Compare and Excel."""
    fixed, source, codes = volume_inputs(db, run, db.get(RunGasSource, run.id))
    channels = read_channel_series(
        db,
        actor,
        run_ids=[run.id],
        qualities=DEFAULT_QUALITY_FILTER,
        quality_breaks=True,
        metric_codes=[
            "agitation",
            "airflow_lpm",
            "temperature",
            "broth_viscosity",
            "broth_density",
            *codes,
        ],
    ).series
    stir = _unique(channels, "agitation")
    flow = _unique(channels, "airflow_lpm")
    usable = [c for c in channels if not c.import_gap]
    rpm = channel_reader(db, usable, "agitation", "RPM") if stir else None
    vessel = db.get(Vessel, run.vessel_id) if run.vessel_id else None
    window = ScaleWindow.model_validate(run.scale_window) if run.scale_window is not None else None
    points: list[tuple[float, float]] = []
    if stir and rpm:
        points = [
            (t, v) for t in stir.points.time_hours.tolist() if (v := rpm(t)) is not None and v >= 0
        ]
    active = [t for t, v in points if v > 0]
    if not stir and flow:
        active = flow.points.time_hours[flow.points.plottable].tolist()
    result = RunScaleRead(
        vessel_id=run.vessel_id,
        vessel_name=vessel.name if vessel is not None else None,
        has_channels=any(
            c.identity.variable_name in {"agitation", "airflow_lpm"} for c in channels
        ),
        window=window,
        suggested=(active[0], active[-1]) if len(active) > 1 and active[0] < active[-1] else None,
        reading_count=len(points),
        points=[points[int(i)] for i in decimate_series(*zip(*points, strict=True), 400).indices]
        if points
        else [],
        assumptions=[],
        means=[],
        warning=None,
    )
    if window is None or vessel is None:
        return result
    geometry = _geometry(vessel)
    volume = working_volume_reader(db, source, window.volume_l or fixed, usable)
    temperature = channel_reader(db, usable, "temperature", "C")
    calibration = do_calibration(run)
    atm = window.pressure_atm or (calibration.head_pressure_atm if calibration else None)
    pressure = (
        ScaleInput(value=atm * STANDARD_ATMOSPHERE_PA, unit="Pa", source="head_pressure")
        if atm is not None
        else None
    )
    density = channel_reader(db, usable, "broth_density", "g/L")
    viscosity = channel_reader(db, usable, "broth_viscosity", "cP")
    present = {c.identity.variable_name for c in channels}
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
    if window.volume_l is not None:
        result.assumptions.append(f"Stated working volume {window.volume_l:g} L")
    elif fixed is not None:
        result.assumptions.append(f"Fixed gas-source volume {fixed:g} L")
    elif source is not None:
        result.assumptions.append("Time-varying working volume")
    if vessel.power_number is not None:
        result.assumptions.append(
            f"Turbulent · Independent impellers × {vessel.impeller_count} · "
            f"Np {vessel.power_number:g} · {vessel.power_number_reference}"
        )

    units = derive_scale_descriptors(None)
    for code, channel, labels in (("agitation", stir, _STIR), ("airflow_lpm", flow, _GAS)):
        times: list[float] = []
        values: dict[ScaleMetric, list[float]] = {k: [] for k in labels}
        reasons: dict[ScaleMetric, str] = {}
        references: set[str] = set()
        if channel is not None:
            trace = channel.points
            clock = trace.time_hours.tolist()
            first = max(0, bisect_right(clock, window.start_hours) - 1)
            stop = bisect_left(clock, window.end_hours) + 1
            times = clock[first:stop]
            cadence = median_positive_interval(trace.time_hours)
            if cadence is not None and any(
                b - a > GAP_FACTOR * cadence for a, b in pairwise(times)
            ):
                reasons = dict.fromkeys(labels, "Gap in readings across this window")
            if len(set(times)) != len(times):
                reasons = dict.fromkeys(labels, "Duplicate reading times")
            native = db.get(Unit, channel.identity.unit_id) if channel.identity.unit_id else None
            sources = [
                db.get(Unit, s.source_unit_id) if s.source_unit_id else native
                for s in trace.sources
            ]
            for index, t in enumerate(times, first):
                if not trace.plottable[index] or trace.value[index] < 0:
                    reasons = dict.fromkeys(labels, "Missing or negative reading")
                    break
                speed = rpm(t) if code == "agitation" and rpm is not None else None
                agitation = (
                    ScaleInput(value=speed, unit="RPM", source=code) if speed is not None else None
                )
                air = None
                origin = sources[int(trace.source[index])]
                if code == "airflow_lpm" and native is not None and origin is not None:
                    raw = ScaleInput(
                        value=float(trace.value[index]), unit=native.symbol, source=code
                    )
                    air = _airflow((raw, native, origin))
                    if air:
                        references.add(air[1].symbol)
                temp = temperature(t) if air and temperature else None
                vol = _volume_input(volume, t, source, window.volume_l or fixed)
                properties: dict[str, ScaleInput] = {}
                if agitation:
                    rho = density(t) if density else None
                    mu = window.viscosity_cp or (viscosity(t) if viscosity else None)
                    if rho is not None and rho > 0:
                        properties["density"] = ScaleInput(
                            value=rho, unit="kg/m³", source="broth_density"
                        )
                    elif "broth_density" in present:
                        reasons["power_per_volume"] = reasons["reynolds_number"] = (
                            "Density missing at a reading"
                        )
                    if mu is not None and mu > 0:
                        properties["viscosity"] = ScaleInput(
                            value=mu / 1000, unit="Pa·s", source="broth_viscosity"
                        )
                    elif "broth_viscosity" in present:
                        reasons["reynolds_number"] = "Viscosity missing at a reading"
                row = derive_scale_descriptors(
                    geometry,
                    agitation=agitation,
                    airflow=air,
                    temperature=_kelvin(temp, t, channel.identity.acquisition.id)
                    if temp is not None
                    else None,
                    volume_at_agitation=vol,
                    volume_at_airflow=vol,
                    pressure=pressure,
                    impeller_count=vessel.impeller_count,
                    **properties,
                )
                for key in labels:
                    field = getattr(row, key)
                    if field.value is None:
                        reasons.setdefault(key, field.reason)
                    else:
                        values[key].append(field.value)
        if len(references) > 1:
            reasons["vvm"] = "Multiple gas flow reference conditions"
        elif references:
            result.assumptions.append(f"Flow reference · {next(iter(references))}")
        for key, label in labels.items():
            reason = reasons.get(key)
            if channel is None:
                subject = "Agitation" if code == "agitation" else "Airflow"
                reason = (
                    f"{subject} missing"
                    if code not in present
                    else f"{subject} is incomplete or ambiguous"
                )
            stats = (
                _covered_mean(times, values[key], window)
                if reason is None and len(times) > 1
                else None
            )
            if reason is None and not stats:
                reason = _TIME
            if stats and not isfinite(stats[0]):
                reason = "nonfinite_result"
            if key == "reynolds_number" and stats and stats[1] <= _LIMIT:
                result.warning = (
                    f"Minimum Re {stats[1]:,.0f} · turbulent power assumes Re above 10,000"
                )
            if (
                key == "reynolds_number"
                and reason is not None
                and "power_per_volume" not in reasons
                and stir is not None
            ):
                result.warning = (
                    "Turbulent power assumption unverified · Reynolds number unavailable"
                )
            result.means.append(
                ScaleMean(
                    metric=key,
                    label=label,
                    unit=getattr(units, key).unit,
                    value=stats[0] if stats and reason is None else None,
                    reason=_REASONS.get(reason, reason) if reason is not None else None,
                    repair=None
                    if reason is None
                    else "volume"
                    if reason == "no_working_volume"
                    else "vessel"
                    if reason == "no_power_number"
                    else "window"
                    if reason in {_TIME, "no_pressure", "Gap in readings across this window"}
                    else "channels",
                    readings=len(times),
                )
            )
    return result
