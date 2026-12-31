"""A hidden target is the generic 404 before the role check and before receipt replay."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import CommandReceipt, DataSource, Experiment, Run
from tests.planning_fixtures import _planning_role
from tests.planning_fixtures import planning as planning

pytestmark = [pytest.mark.integration, pytest.mark.core]

NOT_FOUND = {"detail": {"code": "not_found"}}
STUDY = "/api/experiments/{study}"
STUDY_COMMANDS = {
    "update": ("patch", STUDY, lambda run: {"name": "Renamed", "change_reason": "correction"}),
    "factors": (
        "put",
        STUDY + "/factors",
        lambda run: {
            "factors": [{"name": "pH", "kind": "numeric", "dimensionless": True, "position": 1}]
        },
    ),
    "conditions": (
        "put",
        STUDY + "/conditions",
        lambda run: {
            "assignments": [
                {
                    "unit_id": str(uuid4()),
                    "factor_id": str(uuid4()),
                    "kind": "planned",
                    "value_numeric": "7.0",
                }
            ]
        },
    ),
    "duplicate": ("post", STUDY + "/duplicate", lambda run: {"name": "Follow-up"}),
    "transition": ("post", STUDY + "/transitions", lambda run: {"action": "start"}),
    "unassign": ("post", STUDY + "/runs/{run}/unassign", lambda run: {"reason": "Wrong run"}),
    "add reference": (
        "post",
        STUDY + "/reference-runs",
        lambda run: {"run_id": run, "label": "Benchmark", "position": 1},
    ),
    "remove reference": ("post", STUDY + "/reference-runs/{run}/remove", lambda run: None),
    "responses": (
        "put",
        STUDY + "/responses",
        lambda run: {
            "responses": [{"id": str(uuid4()), "retire": True}],
            "change_reason": "cleanup",
        },
    ),
    "recompute": (
        "post",
        STUDY + "/responses/recompute",
        lambda run: {"run_ids": [run], "spec_version_ids": [str(uuid4())]},
    ),
    "refresh": (
        "post",
        STUDY + "/responses/refresh",
        lambda run: {"run_ids": [run], "spec_version_ids": [str(uuid4())]},
    ),
    "cancel job": ("post", "/api/response-jobs/{job}/cancel", lambda run: None),
}
TARGETED_COMMANDS = {
    "run.update": (
        "patch",
        "/api/runs/{run}",
        {"name": "Renamed", "change_reason": "correction"},
    ),
    "data_source.channel_rules.apply": (
        "post",
        "/api/data-sources/{source}/channel-rules",
        {"source_profile_revision_id": str(uuid4())},
    ),
    "source_profiles.retire": ("post", "/api/source-profiles/{profile}/retire", None),
}


def _hidden(engine) -> dict[str, str]:
    with Session(engine) as db:
        study = Experiment(workspace_id=COMPANY_HISTORY_ID, name="Hidden study")
        run = Run(workspace_id=COMPANY_HISTORY_ID, name="Hidden run", status="completed")
        db.add_all([study, run])
        db.flush()
        source = DataSource(
            workspace_id=COMPANY_HISTORY_ID,
            run_id=run.id,
            source_kind="timeseries",
            source_type="csv_upload",
        )
        db.add(source)
        db.commit()
        return {
            "study": str(study.id),
            "run": str(run.id),
            "source": str(source.id),
            "job": str(uuid4()),
            "profile": str(uuid4()),
        }


def test_a_viewer_naming_a_hidden_study_is_refused_as_not_found(planning):
    client, engine, actor = planning
    hidden = _hidden(engine)
    _planning_role(engine, actor, "viewer")

    for command, (method, path, body) in STUDY_COMMANDS.items():
        response = client.request(
            method,
            path.format(**hidden),
            json=body(hidden["run"]),
            headers={"Idempotency-Key": str(uuid4())},
        )

        assert response.status_code == 404, (command, response.text)
        assert response.json() == NOT_FOUND, command


def test_a_response_history_of_a_hidden_study_is_refused_privately(planning):
    client, engine, _ = planning
    hidden = _hidden(engine)

    response = client.get(
        f"/api/experiments/{hidden['study']}/responses/{uuid4()}/history",
        params={"run_id": hidden["run"]},
    )

    assert response.status_code == 404, response.text
    assert response.json() == NOT_FOUND
    assert response.headers["Cache-Control"] == "private, no-store"


def test_a_key_reused_on_a_hidden_target_is_refused_as_not_found(planning):
    client, engine, _ = planning
    hidden = _hidden(engine)
    for operation, (method, path, body) in TARGETED_COMMANDS.items():
        key = f"reused-{uuid4()}"
        with Session(engine) as db:
            db.add(
                CommandReceipt(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    principal_id=DEVELOPER_USER_ID,
                    principal_type="user",
                    operation=operation,
                    idempotency_key=key,
                    request_hash="0" * 64,
                    status_code=200,
                    result_kind="run",
                    result_id=uuid4(),
                )
            )
            db.commit()

        response = client.request(
            method, path.format(**hidden), json=body, headers={"Idempotency-Key": key}
        )

        assert response.status_code == 404, (operation, response.text)
        assert response.json() == NOT_FOUND, operation
