"""The analysis harness on a seeded campaign no development corpus uses."""

from __future__ import annotations

import pytest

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
    assert exit_status(rows) == 0, render(rows, results)
