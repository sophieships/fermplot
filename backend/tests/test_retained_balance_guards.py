"""Database enforcement of retained balance manifest pins."""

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
from tests.response_fixtures import responses as responses
from tests.retained_graph_fixtures import retained_graph as retained_graph

pytestmark = pytest.mark.integration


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


def test_balance_manifest_pins_are_immutable(retained_graph):
    db, rows = retained_graph
    pin = _pin(db, rows)
    db.add(pin)
    db.commit()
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
