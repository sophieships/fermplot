"""Study lifecycle publication and retained completion evidence."""

import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment, Run, Unit
from app.services import completion_responses
from app.services.scientific_catalog import CatalogueEpochChanged
from tests.migration_fixtures import remove_analysis_plans_for_historical_fixture
from tests.planning_fixtures import (
    _binding_command,
    _counts,
    _create,
    _design_edit,
    _design_seed,
    _execution_rows,
    _planning_role,
    _transition,
    use_unavailable_completion_for_historical_fixture,
)
from tests.planning_fixtures import (
    planning as planning,
)

pytestmark = pytest.mark.integration


def test_lifecycle_completion_freezes_pinned_definitions_and_reopen_retains_evidence(planning):

    client, engine, _ = planning
    experiment_id, factors, units = _design_seed(client)
    with Session(engine) as db:
        catalog = (
            db.query(Unit).filter(Unit.base_unit_id.is_(None)).order_by(Unit.id).limit(2).all()
        )
        catalog_ids = [str(row.id) for row in catalog]
        catalog_names = {str(row.id): row.name for row in catalog}
    for index, catalog_id in enumerate(catalog_ids):
        edited = _design_edit(
            client,
            experiment_id,
            "factors",
            {
                "factors": [
                    {
                        "id": factors[0]["id"],
                        "unit_id": catalog_id,
                        "dimensionless": False,
                    }
                ]
            },
        )
        assert edited.status_code == 200, edited.text
        if index == 0:
            assigned = _design_edit(
                client,
                experiment_id,
                "conditions",
                {
                    "assignments": [
                        {
                            "unit_id": units[0]["id"],
                            "factor_id": factors[0]["id"],
                            "kind": "planned",
                            "value_numeric": "12345678901234567890.123456789012345678",
                        }
                    ]
                },
            )
            assert assigned.status_code == 200, assigned.text
    run_id = _execution_rows(engine)[0]
    bound = _binding_command(
        client, experiment_id, {"bindings": [{"run_id": run_id, "unit_id": units[0]["id"]}]}
    )
    assert bound.status_code == 200, bound.text
    before = client.get(f"/api/experiments/{experiment_id}")
    assert before.json()["started_at"] is not None
    body = {
        "action": "complete",
        "conclusion": "Observed a stable process.",
        "acknowledge_incomplete": True,
        "reason": "No responses were defined.",
    }
    completed = _transition(
        client, experiment_id, body, key="lifecycle-complete-01", etag=before.headers["ETag"]
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["result"]["record_revision"] == str(
        int(before.json()["record_revision"]) + 1
    )
    assert completed.json()["result"]["context_revision"] == before.json()["context_revision"]
    replay = _transition(
        client, experiment_id, body, key="lifecycle-complete-01", etag=before.headers["ETag"]
    )
    assert replay.json() == completed.json() and replay.headers["Command-Replayed"] == "true"
    listed = client.get(f"/api/experiments/{experiment_id}/completion-snapshots")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    snapshot_id = listed.json()["snapshots"][0]["id"]
    path = f"/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}"
    snapshot = client.get(path).json()
    other_id = _create(client, key="snapshot-other-parent").json()["result"]["id"]
    assert (
        client.get(f"/api/experiments/{other_id}/completion-snapshots/{snapshot_id}").status_code
        == 404
    )
    manifest = snapshot["response_manifest"]
    assert manifest["availability"] == "prepared"
    assert manifest["matrix"]["responses"] == []
    assert manifest["incomplete_reasons"] == ["no_response_definitions", "unexecuted_units"]
    assert {
        row["unit_id"] for row in snapshot["context"]["factor_versions"] if row["kind"] == "numeric"
    } == set(catalog_ids)
    assert {
        row["id"]: row["name"] for row in snapshot["context"]["catalogue_units"]
    } == catalog_names
    assert (
        snapshot["context"]["conditions"][0]["value_numeric"]
        == "12345678901234567890.123456789012345678"
    )
    assert snapshot["context"]["runs"][0]["data_revision"] == "7"
    with Session(engine) as db:
        for statement in (
            "UPDATE experiment_completion_snapshots SET conclusion='Rewritten' WHERE id=:id",
            "DELETE FROM experiment_completion_snapshots WHERE id=:id",
            "INSERT INTO experiment_completion_snapshots (workspace_id,experiment_id,record_revision,context_revision,conclusion,change_id,receipt_id,actor_name,actor_principal_id,reason,context_snapshot,response_manifest,digest) SELECT workspace_id,experiment_id,record_revision+1,context_revision,conclusion,change_id,receipt_id,actor_name,actor_principal_id,reason,context_snapshot,response_manifest,repeat('g',64) FROM experiment_completion_snapshots WHERE id=:id",
        ):
            with pytest.raises(IntegrityError) as caught:
                db.execute(text(statement), {"id": snapshot_id})
            assert caught.value.orig.sqlstate == "23514"
            db.rollback()
    assert (
        _design_edit(
            client,
            experiment_id,
            "design-units",
            {"units": [{"id": units[0]["id"], "label": "Blocked"}]},
        ).status_code
        == 409
    )
    reopened = _transition(
        client, experiment_id, {"action": "reopen", "reason": "Follow-up review"}
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["result"]["context_revision"] == before.json()["context_revision"]
    with Session(engine) as db:
        db.query(Unit).filter(Unit.id.in_(catalog_ids)).update(
            {"name": "Edited after completion"}, synchronize_session=False
        )
        db.query(Run).filter(Run.id == run_id).update({"name": "Renamed after completion"})
        db.commit()
    assert client.get(path).json() == snapshot


def test_lifecycle_requires_measurement_acknowledgment_and_rolls_back_fence_failure(
    planning, monkeypatch
):

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    assert _transition(client, experiment_id, {"action": "start"}).status_code == 200
    body = {
        "action": "complete",
        "conclusion": "Conclusion",
        "acknowledge_incomplete": True,
        "reason": "Unavailable responses",
    }
    empty = _transition(client, experiment_id, body)
    assert (
        empty.status_code == 409
        and empty.json()["detail"]["code"] == "completion_requires_home_execution"
    )
    run_id = _execution_rows(engine)[0]
    assert (
        _binding_command(
            client,
            experiment_id,
            {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]},
        ).status_code
        == 200
    )
    missing = _transition(client, experiment_id, {"action": "complete", "conclusion": "Conclusion"})
    assert (
        missing.status_code == 409
        and missing.json()["detail"]["code"] == "completion_acknowledgment_required"
    )
    before = _counts(engine)

    def changed(db, epoch):
        raise CatalogueEpochChanged()

    monkeypatch.setattr(completion_responses, "fence_catalog_epoch", changed)
    conflict = _transition(client, experiment_id, body)
    assert (
        conflict.status_code == 409
        and conflict.json()["detail"]["code"] == "scientific_catalogue_changed"
    )
    assert conflict.headers["Retry-After"] == "1"
    assert _counts(engine) == before
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "active"
    assert client.get(f"/api/experiments/{experiment_id}/completion-snapshots").json()["total"] == 0


def test_lifecycle_admin_archive_restore_and_legacy_classification_do_not_invent_science(planning):
    client, engine, actor = planning
    experiment_id = _create(client).json()["result"]["id"]
    body = {"action": "archive", "reason": "Study cancelled before execution"}
    assert _transition(client, experiment_id, body).status_code == 403
    _planning_role(engine, actor, "admin")
    assert _transition(client, experiment_id, body).status_code == 200
    archived = client.get(f"/api/experiments/{experiment_id}").json()
    assert archived["archived_from_status"] == "planned"
    assert archived["archived_at"] is not None and archived["started_at"] is None
    assert (
        _transition(
            client, experiment_id, {"action": "restore", "reason": "Resume planning"}
        ).status_code
        == 200
    )
    assert client.get(f"/api/experiments/{experiment_id}").json()["status"] == "planned"
    legacy_id, unknown_archive_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.add_all(
            [
                Experiment(
                    id=legacy_id,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Imported",
                    status="legacy",
                    legacy_status="prototype",
                ),
                Experiment(
                    id=unknown_archive_id,
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Old archive",
                    status="archived",
                ),
            ]
        )
        db.commit()
    classified = _transition(
        client,
        legacy_id,
        {
            "action": "classify_legacy",
            "target_status": "completed",
            "reason": "Historical record reviewed",
        },
    )
    assert classified.status_code == 200, classified.text
    historic = client.get(f"/api/experiments/{legacy_id}").json()
    assert historic["status"] == "completed" and historic["legacy_status"] is None
    assert historic["started_at"] is None and historic["completed_at"] is None
    assert client.get(f"/api/experiments/{legacy_id}/completion-snapshots").json()["total"] == 0
    assert (
        _transition(
            client, unknown_archive_id, {"action": "restore", "reason": "Historical restore"}
        ).status_code
        == 422
    )
    restored = _transition(
        client,
        unknown_archive_id,
        {"action": "restore", "reason": "Explicit active classification", "restore_as": "active"},
    )
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/experiments/{unknown_archive_id}").json()["started_at"] is None


@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_completion_pin_upgrade_preserves_populated_unavailable_snapshot(
    planning, guarded_database
):

    client, engine, _ = planning
    experiment_id = _create(client).json()["result"]["id"]
    run_id = _execution_rows(engine)[0]
    assert (
        _binding_command(
            client,
            experiment_id,
            {"bindings": [{"run_id": run_id, "unit": {"sample_role": "control"}}]},
        ).status_code
        == 200
    )
    completed = _transition(
        client,
        experiment_id,
        {
            "action": "complete",
            "conclusion": "Retained R1",
            "acknowledge_incomplete": True,
            "reason": "No responses were defined.",
        },
    )
    assert completed.status_code == 200, completed.text
    use_unavailable_completion_for_historical_fixture(guarded_database)
    with engine.connect() as connection:
        before = connection.execute(
            text("""
            SELECT id, workspace_id, experiment_id, record_revision, context_revision,
                   context_snapshot, response_manifest, digest
            FROM experiment_completion_snapshots
        """)
        ).one()

    def alembic(*arguments):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *arguments],
            cwd=Path(__file__).resolve().parents[1],
            env=guarded_database.child_environment(),
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    remove_analysis_plans_for_historical_fixture(guarded_database)
    alembic("downgrade", "storage_ops_20260905_01")
    alembic("upgrade", "head")
    alembic("check")
    with engine.connect() as connection:
        after = connection.execute(
            text("""
            SELECT id, workspace_id, experiment_id, record_revision, context_revision,
                   context_snapshot, response_manifest, digest
            FROM experiment_completion_snapshots
        """)
        ).one()
        assert after == before
        assert (
            connection.execute(
                text("SELECT publishing_transaction_id FROM experiment_completion_snapshots")
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM experiment_completion_scalar_pins")
            ).scalar_one()
            == 0
        )
