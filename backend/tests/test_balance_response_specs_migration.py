"""Balance definition storage round-trips scalar data and guards downgrade."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.migration_fixtures import _alembic
from tests.response_fixtures import _experiment_with_runs, _put_responses, _spec
from tests.response_fixtures import responses as responses

pytestmark = pytest.mark.integration
_PREVIOUS = "assay_repeats_20261207"
_REVISION = "balance_specs_20261207"


def test_scalar_response_bytes_survive_downgrade_and_upgrade(responses, guarded_database):
    client, engine, _, catalogue = responses
    initial = _alembic(guarded_database, "downgrade", _PREVIOUS)
    assert initial.returncode == 0, initial.stderr
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    endpoint = f"/api/experiments/{experiment}/responses"
    written = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
            ]
        },
    )
    assert written.status_code == 200, written.text
    before = client.get(endpoint)
    assert before.status_code == 200, before.text
    for action, revision in (
        ("upgrade", _REVISION),
        ("downgrade", _PREVIOUS),
        ("upgrade", _REVISION),
    ):
        migration = _alembic(guarded_database, action, revision)
        assert migration.returncode == 0, migration.stderr
        assert client.get(endpoint).content == before.content


def test_downgrade_refuses_to_discard_authored_balance_definitions(responses, guarded_database):
    client, engine, _, _ = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    with Session(engine) as db:
        metric = db.scalar(
            select(MeasurementType.id)
            .where(
                MeasurementType.quantity_kind == "concentration",
                MeasurementType.is_active.is_(True),
            )
            .limit(1)
        )
    written = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {
                    "label": "Net formation",
                    "position": 1,
                    "is_primary": True,
                    "spec": {
                        "schema_version": 2,
                        "inputs": {
                            "concentration": {
                                "metric_id": str(metric),
                                "source_kind": "assay_results",
                            }
                        },
                        "calculation": {
                            "method": "net_formation:v1",
                            "parameters": {"max_bracket_gap_hours": 1},
                        },
                    },
                }
            ]
        },
    )
    assert written.status_code == 200, written.text
    migration = _alembic(guarded_database, "downgrade", _PREVIOUS)
    assert migration.returncode != 0
    assert "stored balance specifications require restoring a compatible backup" in migration.stderr
    listed = client.get(f"/api/experiments/{experiment}/responses")
    assert listed.json()["responses"][0]["active_spec"]["inputs"] == [
        {"input_key": "concentration", "metric_id": str(metric)}
    ]
