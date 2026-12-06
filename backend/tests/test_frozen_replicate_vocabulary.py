"""Read historical completion and publication evidence after the vocabulary upgrade."""

import csv
import io
from copy import deepcopy
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_bytes, payload_digest, sha256_hex
from app.core.study_limits import CONTEXT_BYTES, MANIFEST_BYTES
from app.models.domain import (
    ArtifactMaterialization,
    ExperimentCompletionSnapshot,
    ReportPublication,
    ReportPublicationItem,
)
from app.services.experiment_context import encoded_context
from scripts.retained_restore_rehearsal import release_evidence
from tests.artifact_fixtures import _table_spec
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.migration_fixtures import _alembic, remove_analysis_plans_for_historical_fixture
from tests.planning_fixtures import _planning_role, _transition
from tests.report_publication_fixtures import _artifact, _pin, _place, _published
from tests.report_publication_fixtures import study as study
from tests.test_replicate_kind_vocabulary_migration import PREVIOUS_REVISION

pytestmark = pytest.mark.integration


def _legacy_matrix(matrix, run_ids):
    for row in matrix["rows"]:
        if row["id"] == str(run_ids[0]):
            row["unit"]["replicate_kind"] = "biological"
        else:
            row["unit"].update(replicate_kind="technical", replicate_group="G1")


@pytest.fixture
def frozen_evidence(study, guarded_database):
    artifact, head = _artifact(study, _table_spec(study))
    pins = [_pin("table", artifact, head)]
    _place(study, pins)
    publication_id = UUID(_published(study, pins).json()["result"]["id"])
    completed = _transition(
        study.client,
        study.experiment_id,
        {
            "action": "complete",
            "conclusion": "Both response values are current.",
        },
    )
    assert completed.status_code == 200, completed.text
    study_path = f"/api/experiments/{study.experiment_id}"
    snapshot_id = UUID(
        study.client.get(f"{study_path}/completion-snapshots").json()["snapshots"][0]["id"]
    )

    remove_analysis_plans_for_historical_fixture(guarded_database)
    downgrade = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgrade.returncode == 0, downgrade.stderr
    # Seed retained JSON from the old writer while keeping the real pin relationships.
    owner = create_engine(guarded_database.migration_database_url)
    triggers = (
        ("experiment_completion_snapshots", "trg_completion_snapshots_immutable"),
        ("artifact_materializations", "trg_artifact_materializations_immutable"),
        ("report_publications", "trg_report_publications_immutable"),
        ("report_publication_items", "trg_report_publication_items_immutable"),
    )
    try:
        with Session(owner) as db, db.begin():
            for table, trigger in triggers:
                db.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
            snapshot = db.get_one(ExperimentCompletionSnapshot, snapshot_id)
            completion = deepcopy(snapshot.response_manifest)
            _legacy_matrix(completion["matrix"], study.run_ids)
            snapshot.response_manifest = completion
            snapshot.digest = sha256_hex(
                encoded_context(
                    {
                        "conclusion": snapshot.conclusion,
                        "reason": snapshot.reason,
                        "context": snapshot.context_snapshot,
                        "response_manifest": completion,
                    },
                    maximum=CONTEXT_BYTES + MANIFEST_BYTES,
                )
            )
            completion_digest = snapshot.digest

            publication = db.get_one(ReportPublication, publication_id)
            pin = db.get_one(ReportPublicationItem, (publication_id, 0))
            materialization = db.get_one(ArtifactMaterialization, pin.materialization_id)
            document = deepcopy(publication.manifest)
            item = document["items"][0]
            payload = item["payload"]
            _legacy_matrix(payload["matrix"], study.run_ids)
            materialization.payload = payload
            item["payload_hash"] = pin.payload_hash = materialization.payload_hash = payload_digest(
                payload
            )
            pin.payload_bytes = materialization.payload_bytes = len(
                canonical_bytes(payload, ARTIFACT_V1)
            )
            document["counts"]["payload_bytes"] = pin.payload_bytes
            publication.manifest = document
            encoded = canonical_bytes(document, ARTIFACT_V1)
            publication.manifest_bytes = len(encoded)
            publication.manifest_hash = publication_hash = sha256_hex(encoded)
            db.flush()
            for table, trigger in triggers:
                db.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))
    finally:
        owner.dispose()

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    _planning_role(study.engine, study.actor, "viewer")
    return snapshot_id, completion_digest, publication_id, publication_hash


def _matrix_values(matrix):
    return sorted(
        (row["cells"][0]["scalar"]["value"], row["unit"]["replicate_kind"])
        for row in matrix["rows"]
    )


@pytest.mark.core
def test_legacy_completion_detail_and_matrix_exports(study, frozen_evidence):
    snapshot_id, completion_digest, _, _ = frozen_evidence
    path = f"/api/experiments/{study.experiment_id}"
    detail = study.client.get(f"{path}/completion-snapshots/{snapshot_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["digest"] == completion_digest
    assert _matrix_values(detail.json()["response_manifest"]["matrix"]) == [
        (3.0, "independent"),
        (6.0, "grouped"),
    ]
    params = {"representation": "matrix", "completion_snapshot_id": str(snapshot_id)}
    exported = study.client.get(f"{path}/export", params=params)
    assert exported.status_code == 200, exported.text
    assert _matrix_values(exported.json()["matrix"]) == [(3.0, "independent"), (6.0, "grouped")]
    csv_export = study.client.get(f"{path}/export", params={**params, "format": "csv"})
    assert csv_export.status_code == 200, csv_export.text
    assert sorted(
        (float(row["value"]), row["replicate_kind"])
        for row in csv.DictReader(io.StringIO(csv_export.text))
        if row["row_kind"] == "cell"
    ) == [
        (3.0, "independent"),
        (6.0, "grouped"),
    ]
    with Session(study.engine) as db:
        saved = db.get_one(ExperimentCompletionSnapshot, snapshot_id)
        assert _matrix_values(saved.response_manifest["matrix"]) == [
            (3.0, "biological"),
            (6.0, "technical"),
        ]


def test_legacy_edition_reads_and_passes_strict_restore_validation(study, frozen_evidence):
    _, _, publication_id, publication_hash = frozen_evidence
    detail = study.client.get(f"/api/report-publications/{publication_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["publication"]["manifest_hash"] == publication_hash
    restored = release_evidence(study.engine, publication_id)
    assert sha256_hex(canonical_bytes(restored["manifest"], ARTIFACT_V1)) == publication_hash
    for manifest in (detail.json()["manifest"], restored["manifest"]):
        assert _matrix_values(manifest["items"][0]["payload"]["matrix"]) == [
            (3.0, "biological"),
            (6.0, "technical"),
        ]
