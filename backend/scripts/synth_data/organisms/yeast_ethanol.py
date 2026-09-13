"""Placeholder while the yeast_ethanol family is ported onto the core."""

from __future__ import annotations

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.parametric import CleanSimulation


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Not yet ported."""
    raise NotImplementedError("yeast_ethanol is being ported onto the mechanistic core")
