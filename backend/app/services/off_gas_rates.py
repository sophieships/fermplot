"""Inert-balance gas rates and accumulated amounts on the oxygen outlet clock."""

from collections.abc import Callable, Sequence
from math import isclose, isfinite, ulp

from app.core.analysis_balance_choices import MASS_BASIS_RELATIVE_TOLERANCE, OXYGEN_DROP_MIN
from app.core.oxygen_transfer import (
    MAX_PRESSURE_ATM,
    MIN_PRESSURE_ATM,
    OXYGEN_MOLAR_MASS,
    OxygenTransferRefusal,
    freshwater_saturation_mg_per_l,
    oxygen_transfer,
    water_vapor_pressure_atm,
)
from app.schemas.do_calibration import DOCalibrationDeclare
from app.schemas.run_gas import GasPoint, GasSeries
from app.services.balance.kernel.gas_record import CompositionRate
from app.services.balance.kernel.reading import trapezoid_step
from app.services.balance.kernel.refusals import Refusal

ValueAt = Callable[[float], float | None]
DOInterval = Callable[[float, float], tuple[float, float] | None]

_MASS_BASIS_RATIO = 44.01 / 32.00


def _point(hour: float, value: float | None, reason: str) -> GasPoint:
    if value is None or not isfinite(value):
        return GasPoint(time_hours=hour, value=None, reason=reason)
    return GasPoint(time_hours=hour, value=value)


def _quotient(hour: float, rate: CompositionRate) -> GasPoint:
    drop = rate.oxygen_drop
    if (
        drop is not None
        and drop < OXYGEN_DROP_MIN
        and not isclose(drop, OXYGEN_DROP_MIN, rel_tol=0, abs_tol=ulp(1.0))
    ):
        return _point(hour, None, "oxygen_drop_below_threshold")
    if rate.our <= 0:
        return _point(hour, None, "non_positive_oxygen_uptake")
    return _point(hour, rate.cer / rate.our, "invalid_gas_input")


def _cumulative(points: Sequence[GasPoint], breaks: frozenset[float]) -> list[GasPoint]:
    total = 0.0
    previous = None
    gap = False
    result = []
    for point in points:
        if point.value is None:
            gap |= previous is not None
            result.append(point)
            continue
        if previous is not None and previous.value is not None:
            gap |= point.time_hours in breaks
            if not gap:
                total += trapezoid_step(
                    point.time_hours - previous.time_hours, previous.value, point.value
                )
        result.append(_point(point.time_hours, None if gap else total, "cumulative_gap"))
        previous = point
    return result


def _per_liter(points: Sequence[GasPoint], volume: ValueAt) -> list[GasPoint]:
    result = []
    for point in points:
        liters = volume(point.time_hours)
        result.append(
            point
            if point.value is None
            else _point(
                point.time_hours,
                point.value / liters * 1000 if liters is not None and liters > 0 else None,
                "volume_unavailable",
            )
        )
    return result


def derived_gas_series(
    hours: Sequence[float],
    rates: Sequence[CompositionRate | Refusal | None],
    volume: ValueAt | None,
    breaks: frozenset[float] = frozenset(),
) -> list[GasSeries]:
    """Calculate vessel rates, RQ, cumulative amounts, and available volume-normalized rates."""
    our, cer, rq = [], [], []
    for hour, rate in zip(hours, rates, strict=True):
        if isinstance(rate, CompositionRate):
            our.append(_point(hour, rate.our, "invalid_gas_input"))
            cer.append(_point(hour, rate.cer, "invalid_gas_input"))
            rq.append(_quotient(hour, rate))
        else:
            reason = "input_unavailable" if rate is None else rate.reason
            missing = _point(hour, None, reason)
            our.append(missing)
            cer.append(missing)
            rq.append(missing)
    values = [
        ("vessel_our", "mol/h", our),
        ("vessel_cer", "mol/h", cer),
        ("rq", "mol/mol", rq),
        ("o2_uptake_total", "mol", _cumulative(our, breaks)),
        ("co2_release_total", "mol", _cumulative(cer, breaks)),
    ]
    if volume is not None:
        values.extend(
            [
                ("our", "mmol/(L·h)", _per_liter(our, volume)),
                ("cer", "mmol/(L·h)", _per_liter(cer, volume)),
            ]
        )
    return [
        GasSeries(metric=metric, unit=unit, origin="derived", points=points)
        for metric, unit, points in values
    ]


def oxygen_transfer_series(
    hours: Sequence[float],
    our: Sequence[GasPoint] | None,
    dry_outlet: Sequence[float | None],
    do_interval: DOInterval | None,
    calibration: DOCalibrationDeclare | None,
    breaks: frozenset[float],
) -> list[GasSeries]:
    """Evaluate oxygen transfer capacity and kLa on the outlet oxygen clock."""
    saturation = None
    pressure_ratio = 1.0
    if calibration is not None:
        mg_per_l = freshwater_saturation_mg_per_l(
            calibration.temperature_c, calibration.pressure_atm, calibration.oxygen_fraction
        )
        head_pressure = calibration.head_pressure_atm or calibration.pressure_atm
        if mg_per_l is not None and MIN_PRESSURE_ATM <= head_pressure <= MAX_PRESSURE_ATM:
            saturation = mg_per_l / OXYGEN_MOLAR_MASS
            vapor = water_vapor_pressure_atm(calibration.temperature_c)
            pressure_ratio = (head_pressure - vapor) / (calibration.pressure_atm - vapor)
            pressure_ratio /= calibration.oxygen_fraction

    capacity, kla = [], []
    for index, (hour, outlet) in enumerate(zip(hours, dry_outlet, strict=True)):
        rate = None if our is None else our[index]
        if calibration is None:
            reason = OxygenTransferRefusal.CALIBRATION_MISSING
        elif saturation is None:
            reason = OxygenTransferRefusal.CALIBRATION_OUT_OF_RANGE
        elif rate is None:
            reason = "volume_unavailable"
        elif rate.value is None:
            reason = rate.reason or "input_unavailable"
        elif rate.value <= 0:
            reason = "non_positive_oxygen_uptake"
        elif outlet is None:
            reason = "gas_basis_unresolved"
        elif (
            index == 0
            or hour in breaks
            or do_interval is None
            or (signal := do_interval(hours[index - 1], hour)) is None
        ):
            reason = OxygenTransferRefusal.DO_INTERVAL_UNAVAILABLE
        else:
            do_percent, do_change = signal
            transfer = oxygen_transfer(
                rate.value, outlet * pressure_ratio, do_percent, do_change, saturation
            )
            if not isinstance(transfer, OxygenTransferRefusal):
                capacity.append(GasPoint(time_hours=hour, value=transfer.capacity))
                kla.append(GasPoint(time_hours=hour, value=transfer.kla))
                continue
            reason = transfer
        point = GasPoint(time_hours=hour, value=None, reason=reason)
        capacity.append(point)
        kla.append(point)
    return [
        GasSeries(
            metric="oxygen_transfer_capacity", unit="mmol/(L·h)", origin="derived", points=capacity
        ),
        GasSeries(metric="kla", unit="1/h", origin="derived", points=kla),
    ]


def reported_mass_basis(reported: float, derived: float | None) -> bool:
    """Check whether a positive reported RQ agrees with a mass ratio within tolerance."""
    if derived is None or derived <= 0 or reported <= 0:
        return False
    lower = _MASS_BASIS_RATIO * (1 - MASS_BASIS_RELATIVE_TOLERANCE)
    upper = _MASS_BASIS_RATIO * (1 + MASS_BASIS_RELATIVE_TOLERANCE)
    return lower <= reported / derived <= upper
