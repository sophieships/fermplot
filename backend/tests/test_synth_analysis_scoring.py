"""The analysis harness on a seeded campaign no development corpus uses."""

from __future__ import annotations

import pytest

from scripts.analysis_scoring.quantities import Interval, Refused
from scripts.analysis_scoring.score import score_corpus
from scripts.analysis_scoring.scoring import ALL_MODELS, exit_status, render
from scripts.synth_data.campaign_factory import build_campaign
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.simulator import simulate_campaign

pytestmark = pytest.mark.synth

HOLDOUT_SEED_OFFSET = 9_120_000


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
    assert exit_status(rows) == 0, render(rows, results)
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
