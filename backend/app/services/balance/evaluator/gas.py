"""Build a closure's gas totals from its spec's gas form and the run's included readings.

The arithmetic is ``reactor_gas``'. This module turns each declaration into its argument,
each metric into the series of its ``gas.<path>`` key, and each constant into a number
(``docs/contracts/scientific-specifications.md``, "Gas form").
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from app.schemas.balance_roles import MetricIdentity
from app.schemas.gas_specs import (
    CompositionGas,
    GasConstant,
    RatesGas,
    RateSpec,
    TotalsGas,
    gas_inputs,
)
from app.schemas.scientific_specs import SpecInput
from app.services.balance.kernel.gas import (
    gas_totals_from_composition,
    gas_totals_from_rates,
    gas_totals_from_totals,
    uses_water,
)
from app.services.balance.kernel.gas_record import (
    ControllerRate,
    ControllerTotal,
    FlowSource,
    Fraction,
    GasBasis,
    GasTotals,
    InertGas,
    InletLine,
    Outlet,
    Sign,
)
from app.services.balance.kernel.record import Series
from app.services.balance.kernel.refusals import Refusal


def _fraction(value: SpecInput | GasConstant, key: str, series: Mapping[str, Series]) -> Fraction:
    return value.constant if isinstance(value, GasConstant) else series[key]


def resolve_composition(
    gas: CompositionGas,
    series: Mapping[str, Series],
    identities: Mapping[UUID, MetricIdentity],
) -> tuple[list[InletLine], Outlet]:
    """Bind a composition declaration to prepared series and labeled inlet flows."""
    outlet = gas.outlet
    flow = outlet.flow
    outlet_inert = outlet.inert if flow is None else None
    lines = []
    for name, line in gas.lines.items():
        key = f"gas.lines.{name}"
        setpoint = identities[line.flow.metric_id].quantity_kind == "inlet_gas_flow_setpoint"
        inert = None
        if outlet_inert is not None and line.inert is not None:
            inert = _fraction(line.inert, f"{key}.inert", series)
        lines.append(
            InletLine(
                name,
                series[f"{key}.flow"],
                FlowSource.SETPOINT if setpoint else FlowSource.MEASURED,
                GasBasis(line.flow_basis),
                GasBasis(line.fraction_basis),
                _fraction(line.oxygen, f"{key}.oxygen", series),
                _fraction(line.carbon_dioxide, f"{key}.carbon_dioxide", series),
                inert,
                series.get(f"{key}.water"),
            )
        )
    return lines, Outlet(
        GasBasis(outlet.fraction_basis),
        series["gas.outlet.oxygen"],
        series["gas.outlet.carbon_dioxide"],
        series.get("gas.outlet.flow"),
        None if flow is None else GasBasis(flow.basis),
        None if outlet_inert is None else InertGas(outlet_inert.gas),
        None if outlet_inert is None else series["gas.outlet.inert"],
        series.get("gas.outlet.water"),
    )


def _rate(rate: RateSpec, key: str, series: Mapping[str, Series]) -> ControllerRate:
    volume = rate.divided_by
    divided_by = None if volume is None else _fraction(volume, f"{key}.divided_by", series)
    return ControllerRate(series[f"{key}.rate"], Sign(rate.sign), divided_by)


def gas_totals(
    gas: CompositionGas | RatesGas | TotalsGas,
    series: Mapping[str, Series],
    identities: Mapping[UUID, MetricIdentity],
    *,
    max_bracket_gap_hours: float,
    assay_times: Sequence[float] = (),
) -> GasTotals | Refusal:
    """Return the net oxygen uptake and carbon dioxide release the gas form gives.

    ``series`` holds every gas input's included readings by its key, and ``identities``
    the catalogue facts the role check read: an inlet flow of the setpoint kind is a
    setpoint.
    """
    if isinstance(gas, CompositionGas):
        return gas_totals_from_composition(
            *resolve_composition(gas, series, identities),
            max_bracket_gap_hours=max_bracket_gap_hours,
            assay_times=assay_times,
        )
    if isinstance(gas, RatesGas):
        return gas_totals_from_rates(
            _rate(gas.oxygen_uptake, "gas.oxygen_uptake", series),
            _rate(gas.carbon_dioxide_release, "gas.carbon_dioxide_release", series),
            max_bracket_gap_hours=max_bracket_gap_hours,
            assay_times=assay_times,
        )
    uptake, release = gas.oxygen_uptake, gas.carbon_dioxide_release
    return gas_totals_from_totals(
        ControllerTotal(series["gas.oxygen_uptake.total"], Sign(uptake.sign)),
        ControllerTotal(series["gas.carbon_dioxide_release.total"], Sign(release.sign)),
    )


def fraction_inputs(gas: CompositionGas | RatesGas | TotalsGas) -> set[str]:
    """Return the gas inputs that hold mole fractions, whose values may be dimensionless."""
    return {
        key
        for key, given in gas_inputs(gas).items()
        if {"inlet_gas_fraction", "outlet_gas_fraction"}.intersection(given.kinds)
    }


def unused_gas_inputs(gas: CompositionGas) -> set[str]:
    """Return declared gas inputs the selected outlet-flow method does not read."""
    outlet = gas.outlet
    remainder = outlet.flow is None and outlet.inert is None
    outlet_basis = outlet.fraction_basis if outlet.flow is None else outlet.flow.basis
    streams = [(f"gas.lines.{name}", line, line.flow_basis) for name, line in gas.lines.items()]
    unused = {
        f"{key}.water"
        for key, stream, flow_basis in (*streams, ("gas.outlet", outlet, outlet_basis))
        if stream.water is not None
        and not uses_water(
            GasBasis(flow_basis), GasBasis(stream.fraction_basis), remainder=remainder
        )
    }
    if outlet.flow is not None and outlet.inert is not None:
        unused.add("gas.outlet.inert")
        unused.update(
            f"gas.lines.{name}.inert"
            for name, line in gas.lines.items()
            if isinstance(line.inert, SpecInput)
        )
    return unused
