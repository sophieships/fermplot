"""Effects evidence survives replay and blocks a lossy downgrade."""

import json
from uuid import uuid4

import pytest

from app.core.digests import sha256_hex
from tests.analysis_plan_fixtures import effects_artifact_spec
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail
from tests.migration_fixtures import _alembic
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_effects_captures_api import _complete

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_effects_artifact_migration_replays_with_an_existing_completion_capture(
    study, guarded_database
):
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    study.refresh(study.run_ids)
    [capture] = _complete(study, acknowledge_incomplete=True, reason="No reference result")[
        "effects_captures"
    ]
    for action, revision in (
        ("downgrade", "feed_rate_basis_20261206"),
        ("upgrade", "head"),
        ("downgrade", "feed_rate_basis_20261206"),
        ("upgrade", "head"),
    ):
        answer = _alembic(guarded_database, action, revision)
        assert answer.returncode == 0, answer.stderr
    artifact = _created_artifact(study, effects_artifact_spec(study))
    before = _detail(study, artifact)
    assert before["head_materialization"]["payload"]["capture_id"] == capture["id"]
    refused = _alembic(guarded_database, "downgrade", "feed_rate_basis_20261206")
    assert refused.returncode != 0
    assert "Cannot downgrade with saved Effects artifacts or artifact captures" in refused.stderr
    assert _detail(study, artifact) == before


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_effects_artifact_migration_refuses_an_artifact_capture_without_an_artifact(
    study, guarded_database
):
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    study.refresh(study.run_ids)
    live = study.effects()
    payload = json.dumps(live)
    with study.engine.begin() as db:
        db.exec_driver_sql(
            """
            INSERT INTO experiment_effects_captures (
                id, experiment_id, workspace_id, response_id, plan_revision_id,
                payload, payload_digest, inputs_digest, model_version, cause
            )
            SELECT %s, experiment_id, workspace_id, %s, id, %s, %s, %s, %s, 'artifact'
            FROM experiment_analysis_plan_revisions WHERE experiment_id = %s AND revision = %s
            """,
            (
                uuid4(),
                live["response_id"],
                payload,
                sha256_hex(payload.encode()),
                live["inputs_digest"],
                live["fit"]["model_version"],
                study.experiment_id,
                live["analysis_plan_revision"],
            ),
        )
    refused = _alembic(guarded_database, "downgrade", "feed_rate_basis_20261206")
    assert refused.returncode != 0
    assert "Cannot downgrade with saved Effects artifacts or artifact captures" in refused.stderr
