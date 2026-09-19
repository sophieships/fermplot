"""E. coli recombinant protein process: the glucose model with acetate and off-gas exposed."""

from __future__ import annotations

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.ecoli_glucose import simulate_clean as _simulate
from scripts.synth_data.organisms.parametric import CleanSimulation


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Run the mechanistic E. coli model with recombinant-process columns."""
    return _simulate(recipe, recombinant=True)
