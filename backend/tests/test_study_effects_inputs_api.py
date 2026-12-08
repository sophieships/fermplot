"""Fit prepared Effects inputs after their database session closes."""

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.schemas.prepared_study import PreparedSelection
from app.services.study_effects_inputs import fit_effects, load_effects_inputs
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
