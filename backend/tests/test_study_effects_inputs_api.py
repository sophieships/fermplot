"""Fit prepared Effects inputs after their database session closes."""

import pytest
from sqlalchemy.orm import Session

from app.db import transaction_budget
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.schemas.prepared_study import PreparedSelection
from app.services.effects.retained import inputs as study_effects_inputs
from app.services.effects.retained.inputs import fit_effects, load_effects_inputs
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.core
def test_loaded_effects_fit_matches_the_get_after_session_closes(study):
    study.refresh(study.run_ids)
    with Session(study.engine, close_resets_only=False) as db:
        inputs = load_effects_inputs(
            db, DEVELOPMENT_SANDBOX_ID, study.experiment_id, PreparedSelection()
        )

    fitted = fit_effects(inputs)
    assert [item.outcome for item in fitted.effects.responses] == ["fitted"]
    response = study.client.get(study.root + "/effects")
    assert response.status_code == 200, response.text
    assert fitted.effects.model_dump(mode="json") == response.json()


@pytest.mark.core
@pytest.mark.parametrize("suffix", ["", "/prediction"], ids=["effects", "prediction"])
def test_effects_read_fit_can_outlast_the_snapshot_budget(study, monkeypatch, suffix):
    study.refresh(study.run_ids)
    path = study.root + "/effects"
    expected = study.client.get(path)
    assert expected.status_code == 200, expected.text
    params = {}
    if suffix:
        effects = expected.json()
        path += suffix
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
