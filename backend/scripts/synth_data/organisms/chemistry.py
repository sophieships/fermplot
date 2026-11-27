"""Elemental composition of the simulated species and the gas reference of the reactor core."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

GAS_REFERENCE = {"temperature_c": 0.0, "pressure_atm": 1.0, "molar_volume_l_per_mol": 22.4}
GAS_MOL_PER_L_PER_H_PER_VVM = 60.0 / GAS_REFERENCE["molar_volume_l_per_mol"]
AIR_O2_FRACTION = 0.2095
AIR_CO2_FRACTION = 0.0004
BIOMASS_FORMULA = "CH1.8O0.5N0.2"
BIOMASS_ASH_FRACTION = 0.0


@dataclass(frozen=True)
class Compound:
    """Elemental bookkeeping for one species."""

    molar_mass_g_per_mol: float
    carbon_atoms: float
    degree_of_reduction: float  # electrons per C-mol, NH3 reference for nitrogen
    nitrogen_atoms: float = 0.0

    @property
    def carbon_mol_per_g(self) -> float:
        """Return moles of carbon per gram."""
        return self.carbon_atoms / self.molar_mass_g_per_mol

    @property
    def nitrogen_mol_per_g(self) -> float:
        """Return moles of nitrogen per gram."""
        return self.nitrogen_atoms / self.molar_mass_g_per_mol

    @property
    def electron_mol_per_g(self) -> float:
        """Return moles of available electrons per gram."""
        return self.carbon_mol_per_g * self.degree_of_reduction


# Degrees of reduction follow the standard NH3/H2O/CO2 reference (Roels 1983).
# source: TODO L1 (elemental compositions are textbook values)
COMPOUNDS: dict[str, Compound] = {
    "glucose": Compound(180.156, 6, 4.0),
    "glycerol": Compound(92.094, 3, 4.667),
    "methanol": Compound(32.042, 1, 6.0),
    "lactose": Compound(342.297, 12, 4.0),
    "acetate": Compound(60.052, 2, 4.0),
    # Acetoin C4H8O2, the second B. subtilis overflow product; more reduced than acetate,
    # so excreting it raises RQ. source: docs/synthetic-corpus-sources.md §5
    "acetoin": Compound(88.106, 4, 5.0),
    "ethanol": Compound(46.069, 2, 6.0),
    "lactate": Compound(90.078, 3, 4.0),
    "glutamine": Compound(146.146, 5, 3.6, 2),
    # Lumped feed amino acids CH1.9O0.5N0.25 (per C-mol).
    "amino_acids": Compound(25.43, 1, 4.15, 0.25),
    # Biomass CH1.8O0.5N0.2 (Roels), 0.488 g C per g DCW.
    "biomass": Compound(24.63, 1, 4.2, 0.2),
    # Protein CH1.58O0.31N0.27, 0.538 g C per g.
    "protein": Compound(22.34, 1, 4.15, 0.27),
    "penicillin": Compound(334.39, 16, 4.625, 2),
    "penicilloic_acid": Compound(352.4, 16, 4.625, 2),
    "ammonia": Compound(17.031, 0, 0.0, 1),
    # Assimilable nitrogen counted as the element, at the NH3 reference.
    "nitrogen": Compound(14.007, 0, 0.0, 1),
}


def compound_of(family: Any, species: str) -> Compound:
    """Return the compound behind a species name (families may alias, e.g. lysate)."""
    aliases = getattr(family, "species_compounds", {})
    return COMPOUNDS[aliases.get(species, species)]
