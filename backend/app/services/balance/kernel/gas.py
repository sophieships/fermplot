"""Net oxygen uptake and net carbon dioxide release across a vessel, from its gas.

Off-gas composition, controller rates or controller totals in, two signed cumulative series
in grams or a closed refusal out; no database (``docs/contracts/reactor-gas.md``).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import groupby, pairwise
from typing import NamedTuple

from app.core.composition import FormulaKind, mass_from_amount, molar_mass, read_formula
from app.services.balance.kernel.gas_record import (
    CompositionRate,
    ControllerRate,
    ControllerTotal,
    FlowSource,
    Fraction,
    GasBasis,
    GasForm,
    GasTotals,
    InertGas,
    InletLine,
    NegativeSpan,
    Outlet,
    OutletFlowMethod,
    Sign,
)
from app.services.balance.kernel.rate_integrals import cumulative_from_rate
from app.services.balance.kernel.reading import (
    check_call,
    check_gap,
    knots,
    linear,
    trapezoid,
    trapezoid_step,
)
from app.services.balance.kernel.record import Series
from app.services.balance.kernel.refusals import Channel, Refusal, RefusalReason
from app.services.balance.kernel.vessel import online_value

_OXYGEN = read_formula("O2", FormulaKind.MOLECULAR)
_CARBON_DIOXIDE = read_formula("CO2", FormulaKind.MOLECULAR)
_UPTAKE = (Channel.DELIVERED, "oxygen")
_RELEASE = (Channel.REMOVED, "carbon_dioxide")

_Read = tuple[Fraction | None, Channel, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class GasFractionRefusal(Refusal):
    """A fraction or stream composition outside its range, with its path in the gas form."""

    path: str


class _FlowFractions(NamedTuple):
    oxygen: float
    carbon_dioxide: float
    conserved: float
    dry: float | None


@dataclass(frozen=True, slots=True)
class _Stream:
    inlet_name: str | None
    flow_basis: GasBasis
    fraction_basis: GasBasis
    oxygen: Fraction
    carbon_dioxide: Fraction
    inert: Fraction | None
    water: Series | None

    @property
    def usable(self) -> bool:
        return self.flow_basis is self.fraction_basis or self.water is not None

    @property
    def remainder_known(self) -> bool:
        return self.water is not None or self.flow_basis is self.fraction_basis is GasBasis.DRY

    def reads(self) -> list[_Read]:
        return [
            (self.oxygen, *_UPTAKE),
            (self.carbon_dioxide, *_RELEASE),
            (self.inert, *_UPTAKE),
            (self.water, *_UPTAKE),
        ]

    def per_mole(self, time: float) -> _FlowFractions | Refusal:
        """Return gas fractions per mole of flow and the dry share of that flow, if known.

        The conserved gas is the inert gas where the stream carries one, else the remainder.
        """
        water = None if self.water is None else linear(self.water, time)
        if water is not None and not 0 <= water < 1:
            return Refusal(RefusalReason.OUT_OF_RANGE, *_UPTAKE, time)
        oxygen = _at(self.oxygen, time)
        carbon_dioxide = _at(self.carbon_dioxide, time)
        inert = 0.0 if self.inert is None else _at(self.inert, time)
        path = "outlet" if self.inlet_name is None else f"lines.{self.inlet_name}"
        for name, value, (channel, species) in (
            ("oxygen", oxygen, _UPTAKE),
            ("carbon_dioxide", carbon_dioxide, _RELEASE),
            ("inert", inert, _UPTAKE),
        ):
            if not 0 <= value <= 1:
                return GasFractionRefusal(
                    RefusalReason.OUT_OF_RANGE, channel, species, time, path=f"{path}.{name}"
                )
        fraction_water = water if self.fraction_basis is GasBasis.WET else None
        fraction_sum = math.fsum((oxygen, carbon_dioxide, inert, fraction_water or 0.0))
        if fraction_sum > 1 + math.ulp(1.0):
            return GasFractionRefusal(RefusalReason.OUT_OF_RANGE, time_hours=time, path=path)

        dry_share = None if water is None else 1 - water
        flow_dry = 1.0 if self.flow_basis is GasBasis.DRY else dry_share
        to_flow_basis = 1.0
        if self.flow_basis is not self.fraction_basis:
            assert dry_share is not None
            to_flow_basis = dry_share if self.flow_basis is GasBasis.WET else 1 / dry_share
        conserved = max(0.0, 1 - fraction_sum) if self.inert is None else inert
        return _FlowFractions(
            oxygen * to_flow_basis,
            carbon_dioxide * to_flow_basis,
            conserved * to_flow_basis,
            flow_dry,
        )


def _at(value: Fraction, time: float) -> float:
    return linear(value, time) if isinstance(value, Series) else value


def _sign(sign: Sign) -> float:
    return -1.0 if sign is Sign.REVERSED else 1.0


def _checked(
    series: Series, channel: Channel, species: str, start: float, end: float, gap: float
) -> Refusal | None:
    """Return the refusal the balance gives the series between two times, or None.

    ``online_value`` refuses a repeated time anywhere in the series, and
    ``cumulative_from_rate``, over the readings that bracket the times, a segment wider than
    the cap. Neither value is used.
    """
    times = series.times_hours
    used = slice(bisect_right(times, start) - 1, bisect_left(times, end) + 1)
    window = Series(times[used], series.values[used])
    for checked in (
        online_value(series, start, max_bracket_gap_hours=gap, channel=channel, species=species),
        cumulative_from_rate(window, max_bracket_gap_hours=gap, channel=channel, species=species),
    ):
        if isinstance(checked, Refusal):
            return checked
    return None


def _knots(
    reads: Sequence[_Read], gap: float, assay_times: Sequence[float]
) -> list[float] | Refusal:
    read = [
        (series, channel, species)
        for series, channel, species in reads
        if isinstance(series, Series)
    ]
    if any(not series.times_hours for series, _, _ in read):
        return Refusal(RefusalReason.NO_SHARED_INTERVAL)
    start = max(series.times_hours[0] for series, _, _ in read)
    end = min(series.times_hours[-1] for series, _, _ in read)
    if start >= end:
        return Refusal(RefusalReason.NO_SHARED_INTERVAL)
    if assay_times:
        start, end = max(start, assay_times[0]), min(end, assay_times[-1])
    if start < end:
        for series, channel, species in read:
            refusal = _checked(series, channel, species, start, end, gap)
            if refusal is not None:
                return refusal
    for time in (assay_times[0], assay_times[-1]) if assay_times else ():
        if not start <= time <= end:
            return Refusal(RefusalReason.NO_ONLINE_BRACKET, time_hours=time)
    return knots(start, end, *(series.times_hours for series, _, _ in read))


def _falls(total: Series) -> tuple[NegativeSpan, ...]:
    spans = []
    steps = pairwise(zip(total.times_hours, total.values, strict=True))
    for falling, run in groupby(steps, key=lambda step: step[1][1] < step[0][1]):
        if falling:
            steps_down = list(run)
            (start, before), (end, after) = steps_down[0][0], steps_down[-1][1]
            spans.append(NegativeSpan(start, end, before - after))
    return tuple(spans)


def _totals(
    form: GasForm,
    uptake_g: Series,
    release_g: Series,
    outlet_flow_method: OutletFlowMethod | None = None,
    inert_gas: InertGas | None = None,
    setpoint_lines: tuple[str, ...] = (),
) -> GasTotals:
    return GasTotals(
        form=form,
        outlet_flow_method=outlet_flow_method,
        inert_gas=inert_gas,
        setpoint_lines=setpoint_lines,
        net_oxygen_uptake_g=uptake_g,
        net_carbon_dioxide_release_g=release_g,
        oxygen_given_back=_falls(uptake_g),
        carbon_dioxide_taken_up=_falls(release_g),
    )


def _integrated(
    form: GasForm,
    times: list[float],
    assay_times: Sequence[float],
    exchange: Callable[[float], tuple[float, float] | CompositionRate | Refusal],
    method: OutletFlowMethod | None = None,
    inert_gas: InertGas | None = None,
    setpoints: tuple[str, ...] = (),
) -> GasTotals | Refusal:
    clock = sorted(set(times).union(assay_times))
    rates = {}
    for time in clock:
        rate = exchange(time)
        if isinstance(rate, Refusal):
            return rate
        rates[time] = (rate[0], rate[1])
    merged = []
    sampled = []
    for index, formula in enumerate((_OXYGEN, _CARBON_DIOXIDE)):
        mol_per_hour = [rates[time][index] for time in times]
        cumulative = trapezoid(Series(times, mol_per_hour))
        moles = dict(zip(times, cumulative, strict=True))
        # Starting each prefix from a merged knot keeps other assays out of its integral.
        for time in assay_times:
            if time not in moles:
                left = bisect_left(times, time) - 1
                moles[time] = cumulative[left] + trapezoid_step(
                    time - times[left], mol_per_hour[left], rates[time][index]
                )
        grams = {time: mass_from_amount(formula, value) for time, value in moles.items()}
        merged.append(Series(times, [grams[time] for time in times]))
        sampled.append(Series(clock, [grams[time] for time in clock]))
    totals = _totals(form, merged[0], merged[1], method, inert_gas, setpoints)
    return replace(totals, net_oxygen_uptake_g=sampled[0], net_carbon_dioxide_release_g=sampled[1])


def _stream(source: InletLine | Outlet, flow_basis: GasBasis) -> _Stream:
    return _Stream(
        source.name if isinstance(source, InletLine) else None,
        flow_basis,
        source.fraction_basis,
        source.oxygen,
        source.carbon_dioxide,
        source.inert,
        source.water,
    )


def _method(lines: Sequence[_Stream], outlet: _Stream, measured: bool) -> OutletFlowMethod | None:
    streams = (*lines, outlet)
    if not all(stream.usable for stream in streams):
        return None
    if measured:
        return OutletFlowMethod.MEASURED
    if outlet.inert is not None and all(line.inert is not None for line in lines):
        return OutletFlowMethod.INERT_RATIO
    if all(stream.remainder_known for stream in streams):
        return OutletFlowMethod.REMAINDER
    return None


def uses_water(flow_basis: GasBasis, fraction_basis: GasBasis) -> bool:
    """Return whether measured water participates in the stream's gas calculation."""
    return GasBasis.WET in (flow_basis, fraction_basis)


def _used(stream: _Stream, method: OutletFlowMethod) -> _Stream:
    return replace(
        stream,
        inert=stream.inert if method is OutletFlowMethod.INERT_RATIO else None,
        water=stream.water if uses_water(stream.flow_basis, stream.fraction_basis) else None,
    )


def _exchange(
    flows: Sequence[Series],
    lines: Sequence[_Stream],
    outflow: Series | None,
    outlet: _Stream,
    time: float,
) -> CompositionRate | Refusal:
    inlet = []
    for flow, line in zip(flows, lines, strict=True):
        fractions = line.per_mole(time)
        if isinstance(fractions, Refusal):
            return fractions
        inlet.append((linear(flow, time), fractions))
    outlet_fractions = outlet.per_mole(time)
    if isinstance(outlet_fractions, Refusal):
        return outlet_fractions
    oxygen_out, carbon_dioxide_out, conserved_out, dry_out = outlet_fractions
    if outflow is not None:
        flow_out = linear(outflow, time)
    elif conserved_out <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_OUTLET_INERT, time_hours=time)
    else:
        flow_out = math.fsum(flow * gas.conserved for flow, gas in inlet) / conserved_out
    oxygen_in = math.fsum(flow * gas.oxygen for flow, gas in inlet)
    carbon_dioxide_in = math.fsum(flow * gas.carbon_dioxide for flow, gas in inlet)
    dry_flow_in = math.fsum(flow * gas.dry for flow, gas in inlet if gas.dry is not None)
    oxygen_drop = None
    if (
        dry_out is not None
        and dry_flow_in > 0
        and all(gas.dry is not None or flow == 0 for flow, gas in inlet)
    ):
        oxygen_drop = oxygen_in / dry_flow_in - oxygen_out / dry_out
    return CompositionRate(
        oxygen_in - flow_out * oxygen_out,
        flow_out * carbon_dioxide_out - carbon_dioxide_in,
        oxygen_drop,
    )


@dataclass(frozen=True, slots=True)
class _Composition:
    flows: Sequence[Series]
    lines: Sequence[_Stream]
    outflow: Series | None
    outlet: _Stream
    method: OutletFlowMethod
    reads: Sequence[_Read]

    def rate(self, time: float) -> CompositionRate | Refusal:
        return _exchange(self.flows, self.lines, self.outflow, self.outlet, time)


def _prepare_composition(inlets: Sequence[InletLine], outlet: Outlet) -> _Composition | Refusal:
    names = tuple(line.name for line in inlets)
    if not names or len(set(names)) != len(names):
        raise ValueError("a composition has one or more inlet lines, each with its own name")
    lines = [_stream(line, line.flow_basis) for line in inlets]
    out = _stream(outlet, outlet.fraction_basis if outlet.flow_basis is None else outlet.flow_basis)
    method = _method(lines, out, outlet.flow_mol_per_h is not None)
    if method is None:
        return Refusal(RefusalReason.GAS_BASIS_UNRESOLVED)
    lines, out = [_used(line, method) for line in lines], _used(out, method)
    flows = [line.flow_mol_per_h for line in inlets]
    reads = [
        *((flow, *_UPTAKE) for flow in (*flows, outlet.flow_mol_per_h)),
        *(read for stream in (*lines, out) for read in stream.reads()),
    ]
    return _Composition(flows, lines, outlet.flow_mol_per_h, out, method, reads)


def composition_rates(
    inlets: Sequence[InletLine], outlet: Outlet, knots_hours: Sequence[float]
) -> list[CompositionRate | Refusal]:
    """Evaluate molar exchange at each supplied knot on the composition's common clock."""
    composition = _prepare_composition(inlets, outlet)
    if isinstance(composition, Refusal):
        return [composition for _ in knots_hours]
    series = [
        (value, channel, species)
        for value, channel, species in composition.reads
        if isinstance(value, Series)
    ]
    for value, channel, species in series:
        if (repeated := value.first_repeated_time) is not None:
            return [
                Refusal(RefusalReason.REPEATED_TIME, channel, species, repeated)
                for _ in knots_hours
            ]
    rates = []
    for time in knots_hours:
        missing = next(
            (
                Refusal(RefusalReason.NO_ONLINE_BRACKET, channel, species, time)
                for value, channel, species in series
                if not value.times_hours
                or not value.times_hours[0] <= time <= value.times_hours[-1]
            ),
            None,
        )
        rates.append(composition.rate(time) if missing is None else missing)
    return rates


def gas_totals_from_composition(
    inlets: Sequence[InletLine],
    outlet: Outlet,
    *,
    max_bracket_gap_hours: float,
    assay_times: Sequence[float] = (),
) -> GasTotals | Refusal:
    """Return the totals from inlet and outlet fractions, with the outlet flow's method.

    The outlet flow is the measured one, else the inert gas ratio, else the remainder. Each
    flow multiplies fractions on its own basis, converted by the stream's water fraction.
    A closure supplies its shared assay clock in ``assay_times``, including both bounds.

    Raises:
        ValueError: the gap is not a number or is negative, there is no inlet line, or two
            lines share a name.
    """
    check_gap(max_bracket_gap_hours)
    composition = _prepare_composition(inlets, outlet)
    if isinstance(composition, Refusal):
        return composition
    times = _knots(composition.reads, max_bracket_gap_hours, assay_times)
    if isinstance(times, Refusal):
        return times
    setpoints = tuple(line.name for line in inlets if line.flow_source is FlowSource.SETPOINT)
    inert_gas = outlet.inert_gas if composition.method is OutletFlowMethod.INERT_RATIO else None
    return _integrated(
        GasForm.COMPOSITION,
        times,
        assay_times,
        composition.rate,
        composition.method,
        inert_gas,
        setpoints,
    )


def gas_totals_from_rates(
    oxygen_uptake: ControllerRate,
    carbon_dioxide_release: ControllerRate,
    *,
    max_bracket_gap_hours: float,
    assay_times: Sequence[float] = (),
) -> GasTotals | Refusal:
    """Return the totals from a controller's oxygen uptake and carbon dioxide evolution rates.

    A rate per litre is multiplied back by the volume the controller divided it by.
    A closure supplies its shared assay clock in ``assay_times``, including both bounds.

    Raises:
        ValueError: the gap is not a number or is negative.
    """
    check_gap(max_bracket_gap_hours)
    rates = ((oxygen_uptake, _UPTAKE), (carbon_dioxide_release, _RELEASE))
    reads = [
        read
        for rate, (channel, species) in rates
        for read in (
            (rate.rate, channel, species),
            (rate.divided_by_volume_l, Channel.VOLUME, species),
        )
    ]
    times = _knots(reads, max_bracket_gap_hours, assay_times)
    if isinstance(times, Refusal):
        return times

    def exchange(time: float) -> tuple[float, float] | Refusal:
        values = []
        for rate, (_, species) in rates:
            volume = (
                1.0 if rate.divided_by_volume_l is None else _at(rate.divided_by_volume_l, time)
            )
            if volume <= 0:
                return Refusal(RefusalReason.NON_POSITIVE_VOLUME, Channel.VOLUME, species, time)
            values.append(_sign(rate.sign) * linear(rate.rate, time) * volume)
        return values[0], values[1]

    return _integrated(GasForm.RATES, times, assay_times, exchange)


def gas_totals_from_totals(
    oxygen_uptake: ControllerTotal, carbon_dioxide_release: ControllerTotal
) -> GasTotals | Refusal:
    """Return the totals an instrument reports, each on its own readings, with its sign applied."""
    signed = []
    for total, (channel, species) in ((oxygen_uptake, _UPTAKE), (carbon_dioxide_release, _RELEASE)):
        times = total.total_g.times_hours
        if times:
            refusal = _checked(total.total_g, channel, species, times[0], times[-1], math.inf)
            if refusal is not None:
                return refusal
        signed.append(Series(times, [_sign(total.sign) * grams for grams in total.total_g.values]))
    uptake_g, release_g = signed
    return _totals(GasForm.TOTALS, uptake_g, release_g)


def respiratory_quotient(
    totals: GasTotals, start_hours: float, end_hours: float, *, max_bracket_gap_hours: float
) -> float | Refusal:
    """Return net carbon dioxide release over net oxygen uptake between two times, in moles.

    Net oxygen uptake over the interval that is not positive is refused.

    Raises:
        ValueError: a bound or the gap is not a number, or the bounds are reversed.
    """
    check_call(start_hours, end_hours, max_bracket_gap_hours)
    moles = []
    for series, (channel, species), formula in (
        (totals.net_oxygen_uptake_g, _UPTAKE, _OXYGEN),
        (totals.net_carbon_dioxide_release_g, _RELEASE, _CARBON_DIOXIDE),
    ):
        start_g, end_g = (
            online_value(
                series,
                time,
                max_bracket_gap_hours=max_bracket_gap_hours,
                channel=channel,
                species=species,
            )
            for time in (start_hours, end_hours)
        )
        if isinstance(start_g, Refusal):
            return start_g
        if isinstance(end_g, Refusal):
            return end_g
        moles.append((end_g - start_g) / molar_mass(formula))
    uptake, release = moles
    if uptake <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_CONSUMPTION, species="oxygen")
    return release / uptake
