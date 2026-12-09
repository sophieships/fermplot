"""The kinds of quantity a metric reports, split by whether the kind names a species."""

from typing import Literal, get_args

from app.core.feed_rates import FeedRateKind

SpeciesQuantityKind = Literal[
    "concentration",
    "cell_content",
    "mass_fraction",
    "active_titer",
    "amount_in_vessel",
    "cumulative_amount_delivered",
    "cumulative_amount_removed",
    "cumulative_net_gas_exchange",
    "inlet_gas_fraction",
    "outlet_gas_fraction",
    "volumetric_consumption_rate",
    "volumetric_evolution_rate",
    "vessel_consumption_rate",
    "vessel_evolution_rate",
    "optical_density",
    "partial_pressure",
]
GasFlowQuantityKind = Literal[
    "inlet_gas_flow",
    "inlet_gas_flow_setpoint",
    "outlet_gas_flow",
    "analyser_sample_flow",
]
PlainQuantityKind = Literal[
    "volume",
    "cumulative_volume_withdrawn",
    "vessel_mass",
    "bottle_mass",
    "density",
    "cumulative_mass_delivered",
    "cumulative_volume_delivered",
    FeedRateKind,
    GasFlowQuantityKind,
]
QuantityKind = Literal[SpeciesQuantityKind, PlainQuantityKind]

SPECIES_KINDS: tuple[str, ...] = get_args(SpeciesQuantityKind)
PLAIN_KINDS: tuple[str, ...] = get_args(PlainQuantityKind)
GAS_FLOW_KINDS: frozenset[str] = frozenset(get_args(GasFlowQuantityKind))
CUMULATIVE_KINDS: frozenset[str] = frozenset(
    kind for kind in (*SPECIES_KINDS, *PLAIN_KINDS) if kind.startswith("cumulative_")
)

TITER_MASS_CONCENTRATION_UNIT = "g/L"
CELL_DENSITY_ROOT = "10^6 cells/mL"
REPORTED_IVCD_ROOT = "10^6 cell day/mL"
PAIRED_TITER_SOURCE_UNITS = {"cell_content": "g/g", "mass_fraction": "wt%"}
PAIRED_TITER_PARTNER_UNITS = {
    "cell_content": TITER_MASS_CONCENTRATION_UNIT,
    "mass_fraction": "kg/L",
}
