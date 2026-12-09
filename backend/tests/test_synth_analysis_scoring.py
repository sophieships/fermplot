"""The analysis harness on a seeded campaign no development corpus uses."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

import pytest

from scripts.analysis_scoring.closures import ClosureSpec
from scripts.analysis_scoring.columns import DRY_CELL_WEIGHT, ETHANOL, VOLUME
from scripts.analysis_scoring.corpus import read_corpus
from scripts.analysis_scoring.quantities import carbon_closure
from scripts.analysis_scoring.results import Interval, Measured, Refused
from scripts.analysis_scoring.score import score_corpus
from scripts.analysis_scoring.scoring import ALL_MODELS, exit_status, render
from scripts.synth_data.campaign_factory import build_campaign
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import chemistry
from scripts.synth_data.simulator import simulate_campaign, simulate_recipe

pytestmark = pytest.mark.synth

HOLDOUT_SEED_OFFSET = 9_120_000


def _yeast_run(directory):
    directory.mkdir()
    simulate_recipe(RunRecipe(model_key="yeast_ethanol", seed=11), directory)
    (run,) = read_corpus(directory)
    return run


def test_product_carbon_closure_is_within_scoring_tolerance_of_one_with_biomass_ash(tmp_path):
    run = _yeast_run(tmp_path / "seeded")
    score = carbon_closure(run)

    assert run.truth["balance"]["element_closure"]["biomass"]["ash_fraction"] > 0
    assert isinstance(score, Measured)
    assert score.truth == pytest.approx(1.0, abs=0.01)
    assert score.value == pytest.approx(1.0, abs=0.05)
    assert score.value == pytest.approx(score.truth, rel=0.05)


def test_catalogue_ash_changes_biomass_carbon_in_the_generator_and_scored_closure(
    tmp_path, monkeypatch, request
):
    seeded_run = _yeast_run(tmp_path / "seeded")
    rows = [
        replace(row, fields={**row.fields, "ash_fraction": 0.2})
        if row.fields["code"] == "biomass"
        else row
        for row in chemistry.seed_rows()
    ]
    monkeypatch.setattr(chemistry, "seed_rows", lambda: rows)
    chemistry.biomass.cache_clear()
    request.addfinalizer(chemistry.biomass.cache_clear)
    varied_run = _yeast_run(tmp_path / "varied")

    for run, carbon_mol_per_g in ((seeded_run, 0.038673327), (varied_run, 0.032485595)):
        balance = run.truth["balance"]
        dry_mass = balance["species_ledger"]["biomass"]["final_g"]
        assert balance["carbon_biomass_mol"] == pytest.approx(dry_mass * carbon_mol_per_g, abs=5e-6)
        truth = balance["element_closure"]["carbon"]["pools"]["biomass"]
        assert truth["end_mol"] / dry_mass == pytest.approx(carbon_mol_per_g)
        result = ClosureSpec(run, "carbon").evaluate()
        assert result.closure is not None
        start_mass = run.channels[DRY_CELL_WEIGHT].values[0] * run.channels[VOLUME].values[0]
        assert result.closure.terms["biomass"].start_mol / start_mass == pytest.approx(
            carbon_mol_per_g
        )


def test_a_seeded_campaign_scores_within_the_tolerance_file(tmp_path):
    campaign = build_campaign("company_history_preview")
    holdout = campaign.model_copy(
        update={
            "runs": [
                run.model_copy(update={"seed": run.seed + HOLDOUT_SEED_OFFSET})
                for run in campaign.runs
            ]
        }
    )
    simulate_campaign(holdout, RunRecipe(), tmp_path)

    rows, results = score_corpus(tmp_path)

    scored = {row.quantity: row.n for row in rows if row.model == ALL_MODELS}
    assert scored["growth_rate_chosen_window"] == len(holdout.runs)
    assert scored["mass_closure"] == len(holdout.runs)
    rates_count = sum(run.recipe != "cho_fed_batch" for run in holdout.runs)
    assert scored["cho_qp"] == len(holdout.runs) - rates_count
    specific_rates = {"specific_rate", "mean_specific_rate"}
    for key in specific_rates:
        assert scored[key] == rates_count
    assert all(row.refused == 0 for row in rows if row.quantity in specific_rates | {"cho_qp"})
    judged = [
        row
        for row in rows
        if (row.quantity, row.model, row.judged) != ("specific_rate", ALL_MODELS, {"median"})
    ]
    assert exit_status(judged) == 0, render(rows, results)
    rates = {r.run: r.outcome for r in results if r.quantity == "growth_rate_truth_window"}
    intervals = {r.run: r.outcome for r in results if r.quantity == "growth_rate_interval_coverage"}
    assert intervals.keys() == rates.keys()
    assert any(isinstance(interval, Interval) for interval in intervals.values())
    for run, interval in intervals.items():
        rate = rates[run]
        if isinstance(interval, Interval):
            assert (interval.low + interval.high) / 2 == pytest.approx(rate.value), run
        elif isinstance(rate, Refused):
            assert interval == rate, run
        else:
            assert interval == Refused("autocorrelated_residuals"), run


def test_published_ethanol_formation_counts_simulated_consumption_and_sampling(tmp_path):
    run = _yeast_run(tmp_path / "seeded")
    balance = run.truth["balance"]
    truth = balance["specific_rates"]["ethanol"]
    ethanol = balance["species_ledger"]["ethanol"]

    assert truth["times_h"] == sorted(
        set(run.channels[ETHANOL].times_hours) | set(run.channels[DRY_CELL_WEIGHT].times_hours)
    )
    assert truth["net_formation_g"][0] == 0
    assert truth["net_formation_g"][-1] == pytest.approx(
        ethanol["formed_g"] - ethanol["consumed_g"]
    )
    exposure = truth["biomass_exposure_g_h"]
    assert exposure[0] == 0
    assert all(left < right for left, right in pairwise(exposure))
