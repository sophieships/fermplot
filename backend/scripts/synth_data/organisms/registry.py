"""Registry of synthetic organism/process simulators."""

from __future__ import annotations

from collections.abc import Callable

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import (
    bacillus_secreted,
    cho_fed_batch,
    ecoli_glucose,
    ecoli_recombinant,
    penicillium_penicillin,
    pichia_methanol,
    yeast_ethanol,
)
from scripts.synth_data.organisms.parametric import CleanSimulation

Simulator = Callable[[RunRecipe], CleanSimulation]

SIMULATORS: dict[str, Simulator] = {
    "ecoli_glucose": ecoli_glucose.simulate_clean,
    "ecoli_glucose_baseline": ecoli_glucose.simulate_clean,
    "ecoli_recombinant": ecoli_recombinant.simulate_clean,
    "cho_fed_batch": cho_fed_batch.simulate_clean,
    "pichia_methanol": pichia_methanol.simulate_clean,
    "yeast_ethanol": yeast_ethanol.simulate_clean,
    "bacillus_secreted": bacillus_secreted.simulate_clean,
    "penicillium_penicillin": penicillium_penicillin.simulate_clean,
}


def get_simulator(model_key: str) -> Simulator:
    """Return a simulator for a model key."""
    try:
        return SIMULATORS[model_key]
    except KeyError as exc:
        available = ", ".join(sorted(SIMULATORS))
        raise ValueError(f"Unknown synthetic model {model_key!r}. Available: {available}") from exc
