"""The truth species ledger closes on the simulator's integrated rates for every family."""

from __future__ import annotations

import pytest

from scripts.synth_data.campaign_factory import PROGRAMS
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.registry import get_simulator

pytestmark = pytest.mark.synth

RECIPES = {program["model_key"]: program for program in PROGRAMS}
RECIPES["ecoli_glucose"] = {"model_key": "ecoli_glucose"}
TERMS = ("initial", "formed", "consumed", "delivered", "withdrawn", "final")


@pytest.fixture(scope="module")
def simulate():
    """Return one seeded clean simulation per model key, run once per module."""
    runs = {}

    def run(model_key):
        if model_key not in runs:
            runs[model_key] = get_simulator(model_key)(RunRecipe(seed=11, **RECIPES[model_key]))
        return runs[model_key]

    return run


def _terms(entry):
    unit = next(key.removeprefix("formed_") for key in entry if key.startswith("formed_"))
    return {term: entry[f"{term}_{unit}"] for term in TERMS}


@pytest.mark.parametrize("model_key", sorted(RECIPES))
def test_every_pool_closes_on_its_integrated_rates(simulate, model_key):
    ledger = simulate(model_key).balance["species_ledger"]

    for pool, entry in ledger.items():
        amounts = _terms(entry)
        net_formed = amounts["formed"] - amounts["consumed"]
        inventory = (
            amounts["final"] - amounts["initial"] - amounts["delivered"] + amounts["withdrawn"]
        )
        assert abs(net_formed - inventory) <= 1e-3 * max(abs(net_formed), abs(inventory)), pool
    assert _terms(ledger["biomass"])["withdrawn"] > 0.0
    assert any(_terms(entry)["delivered"] > 0.0 for entry in ledger.values())


@pytest.mark.parametrize("model_key", ["bacillus_secreted", "ecoli_glucose", "ecoli_recombinant"])
def test_counting_samples_raises_the_yield_above_the_inventory_formula(simulate, model_key):
    metrics = simulate(model_key).truth_metrics

    assert metrics["Yxs_net_g_per_g"] > metrics["Yxs_observed_g_per_g"]
    assert metrics["Yxs_formed_g_per_g"] >= metrics["Yxs_net_g_per_g"]
