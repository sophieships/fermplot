"""Database-enforced ownership, immutable pins and complete retained execution graphs."""

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models.domain import (
    AnalysisRun,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    Workspace,
)
from app.services.retained_storage import (
    RetainedStorageError,
    assert_no_retained_evidence,
    assert_retained_paths_unpinned,
)
from tests.retained_graph_fixtures import (
    publish_graph,
)
from tests.retained_graph_fixtures import (
    retained_graph as retained_graph,
)

pytestmark = pytest.mark.integration


def test_complete_graph_pins_source_and_scalar_history(retained_graph):
    db, rows = retained_graph
    manifest, execution, result = publish_graph(db, rows)
    changes = [
        ("UPDATE uploaded_files SET file_path='elsewhere.csv' WHERE id=:id", rows["upload"].id),
        ("UPDATE data_sources SET checksum=:digest WHERE id=:id", rows["source"].id),
        ("DELETE FROM uploaded_files WHERE id=:id", rows["upload"].id),
        ("DELETE FROM scientific_input_manifests WHERE id=:id", manifest.id),
        ("UPDATE analysis_runs SET method_version='max:v1' WHERE id=:id", execution.id),
        ("DELETE FROM analysis_results WHERE id=:id", result.id),
    ]
    for sql, identity in changes:
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.execute(text(sql), {"id": identity, "digest": "c" * 64})
    with pytest.raises(RetainedStorageError, match="evidence_pinned"):
        assert_no_retained_evidence(db, workspace_id=rows["workspace"].id)
    with pytest.raises(RetainedStorageError, match="evidence_pinned"):
        assert_retained_paths_unpinned(db, storage_root=rows["root"], paths=(rows["csv"].parent,))
    assert_retained_paths_unpinned(
        db, storage_root=rows["root"], paths=(rows["root"] / "unrelated",)
    )


def test_graph_requires_complete_contiguous_chunks_and_one_result(retained_graph):
    db, rows = retained_graph
    for column, value in (
        ("chunk_count", 2),
        ("chunk_bytes", 100),
        ("source_count", 2),
        ("observed_count", 1),
    ):
        with db.begin_nested() as savepoint:
            manifest = ScientificInputManifest(
                id=uuid4(),
                workspace_id=rows["workspace"].id,
                run_id=rows["run"].id,
                schema_version=1,
                root_sha256="b" * 64,
                context={},
                observed_count=0,
                chunk_count=0,
                chunk_bytes=0,
                source_count=0,
            )
            setattr(manifest, column, value)
            db.add(manifest)
            db.flush()
            with pytest.raises(IntegrityError, match="incomplete"):
                db.execute(text("SET CONSTRAINTS retained_graph_complete IMMEDIATE"))
            savepoint.rollback()
    with db.begin_nested() as savepoint:
        manifest = ScientificInputManifest(
            id=uuid4(),
            workspace_id=rows["workspace"].id,
            run_id=rows["run"].id,
            schema_version=1,
            root_sha256="b" * 64,
            context={},
            observed_count=0,
            chunk_count=0,
            chunk_bytes=0,
            source_count=0,
        )
        db.add(manifest)
        db.flush()
        db.add(
            AnalysisRun(
                id=uuid4(),
                workspace_id=manifest.workspace_id,
                run_id=manifest.run_id,
                input_manifest_id=manifest.id,
                analysis_type="scientific_scalar",
                method_version="min:v1",
                status="completed",
            )
        )
        db.flush()
        with pytest.raises(IntegrityError, match="exactly one result"):
            db.execute(text("SET CONSTRAINTS retained_execution_result IMMEDIATE"))
        savepoint.rollback()


def test_published_graph_cannot_be_extended_or_truncated(retained_graph):
    db, rows = retained_graph
    manifest, _, _ = publish_graph(db, rows)
    with db.begin_nested() as savepoint:
        db.add(
            ScientificManifestChunk(
                manifest_id=manifest.id,
                workspace_id=manifest.workspace_id,
                ordinal=1,
                blob_id=rows["blob"].id,
                kind="observations",
                record_count=1,
                byte_length=rows["blob"].byte_length,
            )
        )
        with pytest.raises(IntegrityError, match="atomically"):
            db.flush()
        savepoint.rollback()
    for table in (
        "analysis_results",
        "analysis_runs",
        "scientific_manifest_sources",
        "scientific_storage_reservations",
        "retained_storage_capacity",
    ):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.execute(text(f"TRUNCATE {table} CASCADE"))
    assert db.scalar(select(ScientificInputManifest.id)) == manifest.id


def test_sql_cannot_discard_charges_or_cross_workspace_blob_references(retained_graph):
    db, rows = retained_graph
    for statement in (
        "UPDATE retained_storage_capacity SET reserved_bytes=0",
        "UPDATE scientific_storage_budgets SET accounted_bytes=0",
    ):
        with db.begin_nested() as savepoint:
            db.execute(text(statement))
            with pytest.raises(IntegrityError):
                db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            savepoint.rollback()
    with pytest.raises(IntegrityError, match="reservation transition"):
        with db.begin_nested():
            db.execute(
                text("UPDATE scientific_storage_reservations SET remaining_bytes=remaining_bytes+1")
            )
    foreign = Workspace(id=uuid4(), slug=str(uuid4()), name="Foreign retained workspace")
    db.add(foreign)
    db.flush()
    with db.begin_nested() as savepoint:
        db.add(
            ScientificBlob(
                id=uuid4(),
                workspace_id=foreign.id,
                sha256="e" * 64,
                byte_length=2,
                storage_key="foreign/chunk",
                format_version=1,
                creating_reservation_id=rows["reservation"].id,
            )
        )
        with pytest.raises(IntegrityError):
            db.flush()
        savepoint.rollback()


def test_truth_pin_protects_only_consumed_metadata_and_requires_original(retained_graph):
    db, rows = retained_graph
    rows["upload"].upload_metadata = {
        "synthetic_truth_path": f"{rows['source'].id}/truth.json",
        "manifest": {"truth_sha256": "c" * 64},
    }
    db.commit()
    with pytest.raises(IntegrityError, match="incomplete"):
        publish_graph(db, rows, source_role="synthetic_truth", include_original=False)
    db.rollback()
    publish_graph(db, rows, source_role="synthetic_truth")
    with pytest.raises(IntegrityError, match="truth is pinned"):
        with db.begin_nested():
            db.execute(
                text(
                    "UPDATE uploaded_files SET upload_metadata=jsonb_set(upload_metadata,'{synthetic_truth_path}','\"changed.json\"') WHERE id=:id"
                ),
                {"id": rows["upload"].id},
            )
    db.execute(
        text(
            'UPDATE uploaded_files SET upload_metadata=upload_metadata || \'{"unrelated_label":"ok"}\'::jsonb WHERE id=:id'
        ),
        {"id": rows["upload"].id},
    )
    db.commit()
