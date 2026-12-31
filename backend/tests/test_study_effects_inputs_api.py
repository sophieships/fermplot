"""Fit prepared Effects inputs after their database session closes."""

import pytest

from app.db import transaction_budget
from app.services.effects.retained import inputs as study_effects_inputs
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", [("raw", "descriptive", "seeded")], indirect=True)
def test_prediction_fit_can_outlast_the_snapshot_budget(study, monkeypatch):
    path = study.root + "/effects/prediction"
    effects = study.client.get(study.root + "/effects").json()
    params = {
        "response_id": effects["responses"][0]["response_id"],
        "setting": f"{effects['factor_ids']['Dose']}:2",
    }
    expected = study.client.get(path, params=params)
    assert expected.status_code == 200, expected.text

    elapsed = 0
    fit = study_effects_inputs.study_effects

    def fit_after_clock_jump(*args, **kwargs):
        nonlocal elapsed
        elapsed += 3600
        return fit(*args, **kwargs)

    monkeypatch.setattr(transaction_budget, "monotonic", lambda: elapsed)
    monkeypatch.setattr(study_effects_inputs, "study_effects", fit_after_clock_jump)

    response = study.client.get(path, params=params)

    assert response.status_code == 200, response.text
    assert response.json() == expected.json()
    assert elapsed
