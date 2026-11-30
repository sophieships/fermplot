"""The kinds of quantity a metric reports, split by whether the kind names a species."""

from typing import Literal, get_args

SpeciesQuantityKind = Literal[
    "concentration",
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
]
PlainQuantityKind = Literal[
    "volume",
    "cumulative_volume_withdrawn",
    "vessel_mass",
    "bottle_mass",
    "density",
    "cumulative_mass_delivered",
    "cumulative_volume_delivered",
]
QuantityKind = Literal[SpeciesQuantityKind, PlainQuantityKind]

SPECIES_KINDS: tuple[str, ...] = get_args(SpeciesQuantityKind)
PLAIN_KINDS: tuple[str, ...] = get_args(PlainQuantityKind)
