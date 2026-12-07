"""Exercise balance manifest upgrades and the database's acquisition pin guards."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models.domain import (
    Acquisition,
    Run,
    ScientificInputManifest,
    ScientificManifestAcquisition,
)
from tests.migration_fixtures import _alembic
from tests.response_fixtures import _experiment_with_runs, _put_responses, _spec
from tests.response_fixtures import responses as responses
from tests.retained_graph_fixtures import retained_graph as retained_graph

pytestmark = pytest.mark.integration
_PREVIOUS = "balance_specs_20261207"
_REVISION = "balance_manifests_20261207"


def test_balance_manifest_migration_round_trip(guarded_database, retained_graph):
    db, _ = retained_graph
    for action, revision in (
        ("downgrade", _PREVIOUS),
        ("upgrade", _REVISION),
        ("downgrade", _PREVIOUS),
        ("upgrade", _REVISION),
    ):
        migrated = _alembic(guarded_database, action, revision)
        assert migrated.returncode == 0, migrated.stderr
    assert (
        db.scalar(
            text(
                "SELECT (document->>'repeat_relative_difference')::double precision "
                "FROM analysis_convention_versions WHERE version = 2"
            )
        )
        == 0.10
    )


def _pin(db, rows, foreign_run=False):
    workspace_id = rows["workspace"].id
    run_id = rows["run"].id
    acquisition_run = run_id
    if foreign_run:
        acquisition_run = uuid4()
        db.add(Run(id=acquisition_run, workspace_id=workspace_id, name="Another run"))
        db.flush()
    acquisition = Acquisition(
        id=uuid4(),
        run_id=acquisition_run,
        workspace_id=workspace_id,
        source_kind="assay",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "sample_collection"},
    )
    manifest = ScientificInputManifest(
        id=uuid4(),
        workspace_id=workspace_id,
        run_id=run_id,
        schema_version=2,
        root_sha256="b" * 64,
        context={},
        observed_count=0,
        chunk_count=0,
        chunk_bytes=0,
        source_count=0,
    )
    db.add_all([acquisition, manifest])
    db.flush()
    return ScientificManifestAcquisition(
        manifest_id=manifest.id,
        workspace_id=workspace_id,
        run_id=run_id,
        acquisition_id=acquisition.id,
        input_key="consumed_concentration",
    )


def test_balance_manifest_refuses_an_acquisition_from_another_run(retained_graph):
    db, rows = retained_graph
    db.add(_pin(db, rows, foreign_run=True))
    with pytest.raises(IntegrityError, match="scientific_manifest_input_acquisition_fkey"):
        db.flush()


def test_downgrade_refuses_a_pinned_balance_convention(guarded_database, responses):
    client, engine, _, catalogue = responses
    experiment, _, _ = _experiment_with_runs(client, engine, runs=0)
    authored = _put_responses(
        client,
        experiment,
        {
            "responses": [
                {"label": "Scalar", "position": 1, "is_primary": True, "spec": _spec(catalogue)}
            ],
        },
    )
    assert authored.status_code == 200, authored.text
    url = f"/api/experiments/{experiment}/analysis-plan"
    before = client.get(url).json()["current"]
    assert before["convention_version"] == 2

    refused = _alembic(guarded_database, "downgrade", _PREVIOUS)
    assert refused.returncode != 0
    assert "Pinned balance conventions require restoring a compatible backup" in refused.stderr
    assert client.get(url).json()["current"] == before
    assert (
        client.get("/api/analysis-conventions/2").json()["document"]["repeat_relative_difference"]
        == 0.10
    )


def test_balance_manifest_pins_are_immutable_and_block_downgrade(retained_graph, guarded_database):
    db, rows = retained_graph
    pin = _pin(db, rows)
    db.add(pin)
    db.commit()
    migration = _alembic(guarded_database, "downgrade", _PREVIOUS)
    assert migration.returncode != 0
    assert "Retained balance manifests require restoring a compatible backup" in migration.stderr
    for statement in (
        "UPDATE scientific_manifest_acquisitions SET input_key = 'changed'",
        "DELETE FROM scientific_manifest_acquisitions",
        "TRUNCATE scientific_manifest_acquisitions",
    ):
        with (
            pytest.raises(IntegrityError, match="retained scientific evidence is immutable"),
            db.begin_nested(),
        ):
            db.execute(text(statement))
