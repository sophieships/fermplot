"""Authorization and private responses for a study Effects read."""

import pytest

from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from tests.analysis_plan_fixtures import study as study
from tests.delegated_fixtures import VIEWER_USER_ID
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


def test_effects_are_a_private_read_for_workspace_viewers_only(
    study, api_client, principal_factory
):
    viewer = api_client(
        principal=principal_factory(
            "viewer",
            id=VIEWER_USER_ID,
            principal_type="user",
            roles=[],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )
    read = viewer.get(study.root + "/effects")
    assert read.status_code == 200, read.text
    assert read.headers["Cache-Control"] == "private, no-store"
    assert read.json()["active_responses"] == 1
    response_id = read.json()["responses"][0]["response_id"]
    repeated = viewer.get(study.root + "/effects", params={"response_ids": [response_id] * 2})
    assert repeated.status_code == 422
    assert repeated.json() == {
        "detail": {
            "code": "invalid_effects_selection",
            "message": "The selection is invalid for this effects read.",
        }
    }

    outsider = api_client(
        principal=principal_factory(
            "scientist",
            id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            roles=["scientist"],
            workspace_id=COMPANY_HISTORY_ID,
        )
    )
    hidden = outsider.get(study.root + "/effects")

    assert hidden.status_code == 404
    assert hidden.json() == {"detail": {"code": "not_found"}}
    assert hidden.headers["Cache-Control"] == "private, no-store"
