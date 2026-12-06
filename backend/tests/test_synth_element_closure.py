"""The truth's element closure: what the simulation conserved and what its exported file shows."""

from __future__ import annotations

import json
import re
from typing import ClassVar

import numpy as np
import pytest

from scripts.synth_data.campaign_factory import PROGRAMS
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import core
from scripts.synth_data.organisms.balance import expected_closure
from scripts.synth_data.simulator import simulate_recipe

pytestmark = pytest.mark.synth

RECIPES = {program["model_key"]: program for program in PROGRAMS}
RECIPES["ecoli_glucose"] = {"model_key": "ecoli_glucose"}
NITROGEN_COLUMNS = {"Ammonia (mM)": "ammonia", "Total Nitrogen (g/L)": "nitrogen"}
EVERY_COLUMN = (
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Glucose (g/L)",
    "Glucose Delivered (kg)",
    "Acetate (g/L)",
    "CER (mmol/L*hr)",
    "OUR (mmol/L*hr)",
    "Sampled Volume (L)",
)
ACETATE_C_MOL_PER_G = 2 / 60.052


class GlucoseCulture:
    """Grows on fed glucose, secretes a protein and acetate, and keeps no hidden pool."""

    product_compound = "protein"
    biomass_g_per_unit = 1.0
    biomass_amount_unit = "g"
    dead_species = "lysate"
    hidden_species: ClassVar[set[str]] = set()
    species_compounds: ClassVar[dict[str, str]] = {"lysate": "biomass"}

    def boluses(self, state, ctx):
        return {}

    def feeds(self, state, ctx):
        return {"feed": 0.02 if state.time_h >= 4.0 else 0.0}

    def rates(self, state, ctx):
        glucose = state.species.get("glucose", 0.0)
        mu = 0.3 * glucose / (0.2 + glucose)
        return core.Rates(
            mu=mu,
            consumption={"glucose": (2.0 * mu + 0.05) * state.x},
            production={"product": 0.01 * state.x, "acetate": 0.1 * mu * state.x},
        )

    def temperature_setpoint(self, time_h, ctx):
        return 30.0

    def columns(self, state, rates, ctx):
        return {}


@pytest.fixture(scope="module")
def culture():
    planned = {"temperature_c": 30.0, "ph_setpoint": 7.0, "do_setpoint_percent": 30.0}
    return core.run_reactor(
        RunRecipe(duration_h=12.0, dt_h=0.1),
        GlucoseCulture(),
        core.microbial_reactor_config(2.0, planned),
        {"feed": core.FeedSolution("feed", {"glucose": 400.0})},
        planned=planned,
        rng=np.random.default_rng(7),
        initial_species={"glucose": 20.0},
        initial_biomass=0.5,
        initial_custom={},
        lag_h=0.0,
        sampling_profile="microbial",
        batch_end_h=4.0,
    )


@pytest.fixture(scope="module")
def truths(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("element_closure")
    return {
        model_key: json.loads(
            simulate_recipe(RunRecipe(seed=11, **recipe), out_dir).truth_path.read_text()
        )
        for model_key, recipe in RECIPES.items()
    }


def _closure(culture, *, hidden=()):
    exported = [column for column in EVERY_COLUMN if column not in hidden]
    return expected_closure(culture.balance["element_closure"], exported)


def test_a_culture_with_every_pool_exported_closes_carbon_and_electrons_at_one(culture):
    closure = _closure(culture)

    assert culture.state.withdrawn["glucose"] > 0.0
    assert closure["unobserved_terms"] == {}
    assert closure["nitrogen"] is None
    for element in ("carbon", "electrons"):
        assert closure[element]["expected"] == closure[element]["simulated"]
        assert closure[element]["expected"]["closure"] == pytest.approx(1.0, abs=1e-8)


def test_an_unexported_by_product_lowers_carbon_closure_by_its_carbon(culture):
    closure = _closure(culture, hidden=("Acetate (g/L)",))["carbon"]["expected"]
    state = culture.state
    acetate_g = state.species["acetate"] * state.v + state.withdrawn["acetate"]

    assert closure["closure"] < 1.0
    assert closure["unaccounted_mol"] == pytest.approx(acetate_g * ACETATE_C_MOL_PER_G)


def test_unexported_gas_rates_lower_carbon_and_electron_closure(culture):
    closure = _closure(culture, hidden=("CER (mmol/L*hr)", "OUR (mmol/L*hr)"))
    carbon, electrons = closure["carbon"]["expected"], closure["electrons"]["expected"]

    assert carbon["unaccounted_mol"] == pytest.approx(culture.state.co2_mol)
    assert electrons["unaccounted_mol"] == pytest.approx(4.0 * culture.state.o2_mol)
    assert electrons["in_mol"] == closure["electrons"]["simulated"]["in_mol"]
    assert electrons["closure"] < 1.0


@pytest.mark.parametrize("model_key", sorted(RECIPES))
def test_every_model_conserves_carbon_and_electrons(truths, model_key):
    closure = truths[model_key]["balance"]["element_closure"]

    for element in ("carbon", "electrons"):
        assert closure[element]["simulated"]["closure"] == pytest.approx(1.0, abs=1e-8)


@pytest.mark.parametrize("model_key", sorted(RECIPES))
def test_a_hidden_by_product_pool_gives_an_expected_carbon_closure_below_one(truths, model_key):
    closure = truths[model_key]["balance"]["element_closure"]

    assert any({"end", "withdrawn"} <= set(terms) for terms in closure["unobserved_terms"].values())
    assert closure["carbon"]["expected"]["closure"] < 1.0


@pytest.mark.parametrize("model_key", sorted(RECIPES))
def test_nitrogen_is_in_the_ledger_and_closure_of_every_model_exporting_it(truths, model_key):
    truth = truths[model_key]
    exported = {metric for group in truth["series_groups"] for metric in group["metrics"]}
    pools = {NITROGEN_COLUMNS[column] for column in exported & NITROGEN_COLUMNS.keys()}
    closure = truth["balance"]["element_closure"]
    unobserved = closure["unobserved_terms"]

    assert (closure["nitrogen"] is not None) == bool(pools)
    for pool in pools:
        assert truth["balance"]["species_ledger"][pool]["initial_g"] > 0.0
        assert closure["nitrogen"]["pools"][pool]["start_mol"] > 0.0
        assert {"start", "end", "withdrawn"}.isdisjoint(unobserved.get(pool, []))


def test_the_gas_reference_and_biomass_composition_agree_with_themselves(truths):
    for truth in truths.values():
        closure = truth["balance"]["element_closure"]
        gas, biomass = closure["gas_reference"], closure["biomass"]
        ideal_l_per_mol = 0.0820574 * (273.15 + gas["temperature_c"]) / gas["pressure_atm"]
        atoms = dict(re.findall(r"([CHON])([\d.]*)", biomass["formula"]))
        count = {element: float(atoms[element] or 1) for element in "CHON"}
        molar_mass = (
            12.011 * count["C"] + 1.008 * count["H"] + 15.999 * count["O"] + 14.007 * count["N"]
        )

        assert gas["molar_volume_l_per_mol"] == pytest.approx(ideal_l_per_mol, rel=2e-3)
        assert count["C"] == 1.0
        assert biomass["degree_of_reduction"] == pytest.approx(
            4 + count["H"] - 2 * count["O"] - 3 * count["N"]
        )
        assert biomass["molar_mass_g_per_c_mol"] * (1 - biomass["ash_fraction"]) == pytest.approx(
            molar_mass, rel=1e-3
        )
