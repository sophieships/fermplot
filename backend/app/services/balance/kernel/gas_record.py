"""Inputs and results of gas exchange and its cumulative totals.

Flows arrive in mol/h, a controller rate in mol/(L·h) or mol/h and a controller total in
grams. Every declaration is required; none has a default. ``balance.kernel.gas`` reads them
(``docs/contracts/reactor-gas.md``, "Inputs").
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import NamedTuple

from app.services.balance.kernel.reading import check_number
from app.services.balance.kernel.record import Series

Fraction = Series | float


class GasBasis(StrEnum):
    """Whether a flow or a stream's fractions count the water in the gas (wet) or leave it out."""

    DRY = "dry"
    WET = "wet"


class FlowSource(StrEnum):
    """Whether an inlet flow is a meter reading or the flow the controller was asked to deliver."""

    MEASURED = "measured"
    SETPOINT = "setpoint"


class InertGas(StrEnum):
    """A gas the culture neither takes up nor gives off."""

    NITROGEN = "nitrogen"
    ARGON = "argon"


class Sign(StrEnum):
    """Whether a positive value is oxygen taken up or carbon dioxide released, or the opposite."""

    AS_NAMED = "as_named"
    REVERSED = "reversed"


def _constant(value: Fraction | None, name: str) -> None:
    if value is None or isinstance(value, Series):
        return
    check_number(value, name)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True, slots=True)
class InletLine:
    """One gas supply into the vessel: its process inlet flow and its fractions, each on a basis.

    ``inert`` is the fraction of the outlet's inert gas in this line, and ``water`` the
    measured mole fraction of water in it, on the wet basis.
    """

    name: str
    flow_mol_per_h: Series
    flow_source: FlowSource
    flow_basis: GasBasis
    fraction_basis: GasBasis
    oxygen: Fraction
    carbon_dioxide: Fraction
    inert: Fraction | None
    water: Series | None

    def __post_init__(self) -> None:
        """Store the declarations as enums; reject an empty name or a non-finite constant."""
        if not self.name.strip():
            raise ValueError("an inlet line has a name")
        object.__setattr__(self, "flow_source", FlowSource(self.flow_source))
        object.__setattr__(self, "flow_basis", GasBasis(self.flow_basis))
        object.__setattr__(self, "fraction_basis", GasBasis(self.fraction_basis))
        for value, name in (
            (self.oxygen, "oxygen"),
            (self.carbon_dioxide, "carbon_dioxide"),
            (self.inert, "inert"),
        ):
            _constant(value, name)


@dataclass(frozen=True, slots=True)
class Outlet:
    """The gas leaving the vessel: its fractions on a basis, and what else was measured in it.

    ``flow_mol_per_h`` is a measured process outlet flow, given with its ``flow_basis``.
    ``inert`` is the measured fraction of ``inert_gas``, and ``water`` the measured mole
    fraction of water, on the wet basis.
    """

    fraction_basis: GasBasis
    oxygen: Series
    carbon_dioxide: Series
    flow_mol_per_h: Series | None
    flow_basis: GasBasis | None
    inert_gas: InertGas | None
    inert: Series | None
    water: Series | None

    def __post_init__(self) -> None:
        """Store the declarations as enums; reject a flow or inert fraction missing its partner."""
        if (self.flow_mol_per_h is None) != (self.flow_basis is None):
            raise ValueError("a measured outlet flow and its basis are given together")
        if (self.inert_gas is None) != (self.inert is None):
            raise ValueError("an outlet inert fraction and its gas are given together")
        object.__setattr__(self, "fraction_basis", GasBasis(self.fraction_basis))
        if self.flow_basis is not None:
            object.__setattr__(self, "flow_basis", GasBasis(self.flow_basis))
        if self.inert_gas is not None:
            object.__setattr__(self, "inert_gas", InertGas(self.inert_gas))


@dataclass(frozen=True, slots=True)
class ControllerRate:
    """A rate a controller computed: per litre of the volume it divided by, or for the vessel.

    ``rate`` is in mol/(L·h) with a volume in litres, and in mol/h with none.
    """

    rate: Series
    sign: Sign
    divided_by_volume_l: Series | float | None

    def __post_init__(self) -> None:
        """Store the sign as its enum; reject a declared volume that is not a number."""
        object.__setattr__(self, "sign", Sign(self.sign))
        _constant(self.divided_by_volume_l, "divided_by_volume_l")


@dataclass(frozen=True, slots=True)
class ControllerTotal:
    """A cumulative amount in grams that an instrument reports, with its sign."""

    total_g: Series
    sign: Sign

    def __post_init__(self) -> None:
        """Store the sign as its enum, so a misspelt sign fails here."""
        object.__setattr__(self, "sign", Sign(self.sign))


class GasForm(StrEnum):
    """Which of the three input forms a result was computed from."""

    COMPOSITION = "composition"
    RATES = "rates"
    TOTALS = "totals"


class OutletFlowMethod(StrEnum):
    """Where a composition result's outlet flow comes from."""

    MEASURED = "measured"
    INERT_RATIO = "inert_ratio"
    REMAINDER = "remainder"


@dataclass(frozen=True, slots=True)
class NegativeSpan:
    """A run of consecutive falling steps of a total, and the grams it falls by, above 0."""

    start_hours: float
    end_hours: float
    amount_g: float


@dataclass(frozen=True, slots=True)
class GasTotals:
    """Net exchange across the vessel as two signed cumulative series in grams.

    Net oxygen uptake is oxygen in minus oxygen out, and net carbon dioxide release is carbon
    dioxide out minus carbon dioxide in. Falling spans are measured on the integration knots
    or on the controller's reported totals. A composition result names its outlet-flow method,
    the inert gas it used and every inlet line whose flow is a setpoint.
    """

    form: GasForm
    outlet_flow_method: OutletFlowMethod | None
    inert_gas: InertGas | None
    setpoint_lines: tuple[str, ...]
    net_oxygen_uptake_g: Series
    net_carbon_dioxide_release_g: Series
    oxygen_given_back: tuple[NegativeSpan, ...]
    carbon_dioxide_taken_up: tuple[NegativeSpan, ...]


class CompositionRate(NamedTuple):
    """Molar exchange per hour and the dry oxygen fraction drop, if available."""

    our: float
    cer: float
    oxygen_drop: float | None
