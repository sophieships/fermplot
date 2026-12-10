"""The gas form of a closure spec: what a rig and its analyser give, as metrics or constants.

Every declaration is required and has no default; an optional measurement is a metric or
``None``, never left out (``docs/contracts/scientific-specifications.md``, "Gas form").
"""

from __future__ import annotations

from collections.abc import Mapping
from math import fsum
from typing import Annotated, Literal, NamedTuple

from pydantic import Field, model_validator

from app.core.gas_references import MOLAR_FLOW_ROOT
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.schemas.common import Closed, FiniteNumber
from app.schemas.scientific_specs import SpecInput

GasBasis = Literal["dry", "wet"]
GasSign = Literal["as_named", "reversed"]
InertGas = Literal["nitrogen", "argon"]
GasExchange = Literal["oxygen_uptake", "carbon_dioxide_release"]

_INERT_SPECIES: Mapping[InertGas, str] = {"nitrogen": "dinitrogen", "argon": "argon"}
EXCHANGE_SPECIES: Mapping[GasExchange, str] = {
    "oxygen_uptake": "oxygen",
    "carbon_dioxide_release": "carbon_dioxide",
}
_RATE_KINDS: Mapping[GasExchange, tuple[str, str]] = {
    "oxygen_uptake": ("volumetric_consumption_rate", "vessel_consumption_rate"),
    "carbon_dioxide_release": ("volumetric_evolution_rate", "vessel_evolution_rate"),
}
GAS_INPUT_UNITS: Mapping[str, str] = {
    **dict.fromkeys(GAS_FLOW_KINDS, MOLAR_FLOW_ROOT),
    "inlet_gas_fraction": "mol/mol",
    "outlet_gas_fraction": "mol/mol",
    "volumetric_consumption_rate": "mol/(L·h)",
    "volumetric_evolution_rate": "mol/(L·h)",
    "vessel_consumption_rate": MOLAR_FLOW_ROOT,
    "vessel_evolution_rate": MOLAR_FLOW_ROOT,
    "cumulative_net_gas_exchange": "g",
    "volume": "L",
}


class GasConstant(Closed):
    """A fraction or a volume declared once for the rig, in place of a metric."""

    constant: FiniteNumber


class InletLineSpec(Closed):
    """One gas supply: its process flow, the basis of the flow and the fractions, its gas."""

    flow: SpecInput
    flow_basis: GasBasis
    fraction_basis: GasBasis
    oxygen: SpecInput | GasConstant
    carbon_dioxide: SpecInput | GasConstant
    inert: SpecInput | GasConstant | None
    water: SpecInput | None


class OutletFlowSpec(Closed):
    """A measured process outlet flow and its basis."""

    flow: SpecInput
    basis: GasBasis


class OutletInertSpec(Closed):
    """The inert gas measured in the outlet and its fraction."""

    gas: InertGas
    fraction: SpecInput


class OutletSpec(Closed):
    """The gas leaving the vessel: its fractions on a basis, and what else was measured."""

    fraction_basis: GasBasis
    oxygen: SpecInput
    carbon_dioxide: SpecInput
    flow: OutletFlowSpec | None
    inert: OutletInertSpec | None
    water: SpecInput | None


class CompositionGas(Closed):
    """Off-gas composition: each inlet line by name, and the outlet."""

    form: Literal["composition"]
    lines: dict[str, InletLineSpec] = Field(min_length=1)
    outlet: OutletSpec

    @model_validator(mode="after")
    def _lines_fit_the_outlet(self) -> CompositionGas:
        for name, line in self.lines.items():
            if not name.strip():
                raise ValueError("an inlet line has a name")
            if (line.inert is None) != (self.outlet.inert is None):
                raise ValueError(
                    f"inlet line {name} gives an inert fraction exactly when the outlet does"
                )
            fractions = []
            for part in ("oxygen", "carbon_dioxide", "inert"):
                given = getattr(line, part)
                if isinstance(given, GasConstant):
                    if not 0 <= given.constant <= 1:
                        raise ValueError(
                            f"inlet line {name} {part} mole fraction must be in [0, 1]"
                        )
                    fractions.append(given.constant)
            if fsum(fractions) > 1:
                raise ValueError(f"inlet line {name} static mole fractions sum to more than 1")
        return self


class RateSpec(Closed):
    """A controller rate, its sign, and the volume it was divided by: metric, constant or none."""

    rate: SpecInput
    sign: GasSign
    divided_by: SpecInput | GasConstant | None


class RatesGas(Closed):
    """A controller's oxygen uptake and carbon dioxide evolution rates."""

    form: Literal["rates"]
    oxygen_uptake: RateSpec
    carbon_dioxide_release: RateSpec


class TotalSpec(Closed):
    """A cumulative net exchange an instrument reports, and its sign."""

    total: SpecInput
    sign: GasSign


class TotalsGas(Closed):
    """An instrument's cumulative oxygen uptake and carbon dioxide release."""

    form: Literal["totals"]
    oxygen_uptake: TotalSpec
    carbon_dioxide_release: TotalSpec


class GasFromRunDeclaration(Closed):
    """Resolve the rig's composition from each run's gas source declaration."""

    form: Literal["from_run_declaration"]


GasFormSpec = Annotated[
    CompositionGas | RatesGas | TotalsGas | GasFromRunDeclaration, Field(discriminator="form")
]


class GasInput(NamedTuple):
    """A gas form's metric input, with the quantity kinds and the species it binds."""

    spec_input: SpecInput
    kinds: tuple[str, ...]
    species: str | None


def _composition_inputs(gas: CompositionGas) -> dict[str, GasInput]:
    outlet = gas.outlet
    inert = None if outlet.inert is None else _INERT_SPECIES[outlet.inert.gas]
    keyed: dict[str, GasInput] = {}
    for name, line in gas.lines.items():
        keyed[f"gas.lines.{name}.flow"] = GasInput(
            line.flow, ("inlet_gas_flow", "inlet_gas_flow_setpoint"), None
        )
        for part, species in (
            ("oxygen", "oxygen"),
            ("carbon_dioxide", "carbon_dioxide"),
            ("inert", inert),
            ("water", "water"),
        ):
            given = getattr(line, part)
            if isinstance(given, SpecInput):
                fraction = GasInput(given, ("inlet_gas_fraction",), species)
                keyed[f"gas.lines.{name}.{part}"] = fraction
    measured = {
        "oxygen": (outlet.oxygen, "oxygen"),
        "carbon_dioxide": (outlet.carbon_dioxide, "carbon_dioxide"),
        "inert": (None if outlet.inert is None else outlet.inert.fraction, inert),
        "water": (outlet.water, "water"),
    }
    for part, (given, species) in measured.items():
        if given is not None:
            keyed[f"gas.outlet.{part}"] = GasInput(given, ("outlet_gas_fraction",), species)
    if outlet.flow is not None:
        keyed["gas.outlet.flow"] = GasInput(outlet.flow.flow, ("outlet_gas_flow",), None)
    return keyed


def gas_inputs(gas: GasFormSpec) -> dict[str, GasInput]:
    """Return every metric input of the gas form, keyed ``gas.<path>``, in the form's order."""
    if isinstance(gas, CompositionGas):
        return _composition_inputs(gas)
    if isinstance(gas, GasFromRunDeclaration):
        return {}
    keyed: dict[str, GasInput] = {}
    for exchange, species in EXCHANGE_SPECIES.items():
        if isinstance(gas, TotalsGas):
            total = getattr(gas, exchange)
            kinds = ("cumulative_net_gas_exchange",)
            keyed[f"gas.{exchange}.total"] = GasInput(total.total, kinds, species)
            continue
        rate: RateSpec = getattr(gas, exchange)
        per_litre, per_vessel = _RATE_KINDS[exchange]
        kind = per_vessel if rate.divided_by is None else per_litre
        keyed[f"gas.{exchange}.rate"] = GasInput(rate.rate, (kind,), species)
        if isinstance(rate.divided_by, SpecInput):
            keyed[f"gas.{exchange}.divided_by"] = GasInput(rate.divided_by, ("volume",), None)
    return keyed
