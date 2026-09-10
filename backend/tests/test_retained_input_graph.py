"""Database-enforced ownership, immutable pins and complete retained execution graphs."""

import hashlib
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    DataSource,
    RetainedStorageCapacity,
    Run,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    UploadedFile,
    Workspace,
)
from app.services.retained_input_files import install_retained_chunk
from app.services.retained_storage import (
    RetainedStorageError,
    assert_no_retained_evidence,
    assert_retained_paths_unpinned,
    retained_file_exclusion,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def retained_graph(guarded_database, tmp_path):
    engine = create_engine(guarded_database.database_url)
    with Session(engine, expire_on_commit=False) as db:
        workspace = Workspace(id=uuid4(), slug=str(uuid4()), name="Synthetic retained storage test")
        db.add(workspace)
        db.flush()
        run = Run(id=uuid4(), workspace_id=workspace.id, name="Retained graph test")
        source_id = uuid4()
        csv = tmp_path / str(source_id) / "original.csv"
        csv.parent.mkdir()
        csv.write_bytes(b"Time,Probe\n0,1\n")
        upload = UploadedFile(
            id=uuid4(),
            workspace_id=workspace.id,
            filename=csv.name,
            file_path=f"{source_id}/{csv.name}",
            file_size=csv.stat().st_size,
        )
        db.add_all([run, upload])
        db.flush()
        source = DataSource(
            id=source_id,
            workspace_id=workspace.id,
            run_id=run.id,
            uploaded_file_id=upload.id,
            source_type="csv_upload",
            source_kind="timeseries",
            checksum=hashlib.sha256(csv.read_bytes()).hexdigest(),
        )
        capacity = RetainedStorageCapacity(
            id=1,
            volume_device=tmp_path.stat().st_dev,
            minimum_free_bytes=0,
            reserved_bytes=1024,
            measurement_digest=hashlib.sha256(
                b"synthetic unit-test capacity, not deployment approval"
            ).hexdigest(),
        )
        budget = ScientificStorageBudget(
            workspace_id=workspace.id,
            retained_limit_bytes=1024,
            accounted_bytes=0,
            reserved_bytes=1024,
            measurement_digest=capacity.measurement_digest,
        )
        reservation = ScientificStorageReservation(
            id=uuid4(),
            workspace_id=workspace.id,
            request_id=uuid4(),
            attempt_id=uuid4(),
            purpose="scalar",
            byte_ceiling=1024,
            remaining_bytes=1024,
            state="active",
        )
        db.add_all([source, capacity, budget, reservation])
        db.commit()
        with retained_file_exclusion(tmp_path, (tmp_path / ".scientific-inputs",)):
            file = install_retained_chunk(tmp_path, workspace.id, b"{}\n", checkpoint=lambda: None)
        blob = ScientificBlob(
            id=uuid4(),
            workspace_id=workspace.id,
            sha256=file.sha256,
            byte_length=file.byte_length,
            storage_key=file.storage_key,
            format_version=1,
            creating_reservation_id=reservation.id,
        )
        db.add(blob)
        reservation.remaining_bytes -= file.byte_length
        capacity.reserved_bytes -= file.byte_length
        budget.reserved_bytes -= file.byte_length
        budget.accounted_bytes += file.byte_length
        db.commit()
        yield (
            db,
            dict(
                workspace=workspace,
                run=run,
                upload=upload,
                source=source,
                blob=blob,
                capacity=capacity,
                budget=budget,
                reservation=reservation,
                root=tmp_path,
                csv=csv,
            ),
        )
    engine.dispose()


def publish_graph(db, rows, *, source_role="original_upload", include_original=True):
    manifest = ScientificInputManifest(
        id=uuid4(),
        workspace_id=rows["workspace"].id,
        run_id=rows["run"].id,
        schema_version=1,
        root_sha256="b" * 64,
        context={},
        observed_count=0,
        chunk_count=1,
        chunk_bytes=rows["blob"].byte_length,
        source_count=1 if source_role == "original_upload" or not include_original else 2,
    )
    db.add(manifest)
    db.flush()
    db.add(
        ScientificManifestChunk(
            manifest_id=manifest.id,
            workspace_id=manifest.workspace_id,
            ordinal=0,
            blob_id=rows["blob"].id,
            kind="provenance",
            record_count=1,
            byte_length=rows["blob"].byte_length,
        )
    )
    db.flush()
    roles = (
        ["original_upload"]
        if source_role == "original_upload"
        else (["original_upload", "synthetic_truth"] if include_original else ["synthetic_truth"])
    )
    for role in roles:
        key = (
            rows["upload"].file_path
            if role == "original_upload"
            else rows["upload"].upload_metadata["synthetic_truth_path"]
        )
        digest = (
            rows["source"].checksum
            if role == "original_upload"
            else rows["upload"].upload_metadata["manifest"]["truth_sha256"]
        )
        db.add(
            ScientificManifestSource(
                manifest_id=manifest.id,
                workspace_id=manifest.workspace_id,
                data_source_id=rows["source"].id,
                uploaded_file_id=rows["upload"].id,
                original_storage_key=key,
                storage_key=key,
                role=role,
                sha256=digest,
                byte_length=rows["csv"].stat().st_size,
                provenance_chunk_ordinal=0,
            )
        )
    db.flush()
    execution = AnalysisRun(
        id=uuid4(),
        workspace_id=manifest.workspace_id,
        run_id=manifest.run_id,
        input_manifest_id=manifest.id,
        analysis_type="scientific_scalar",
        method_version="min:v1",
        status="completed",
    )
    db.add(execution)
    db.flush()
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=execution.id,
        result_type="scientific_scalar",
        scalar_outputs={"outcome": "missing"},
    )
    db.add(result)
    db.commit()
    return manifest, execution, result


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
        with pytest.raises(IntegrityError, match="incomplete"):
            with db.begin_nested():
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
                db.execute(text("SET CONSTRAINTS retained_graph_complete IMMEDIATE"))
    with pytest.raises(IntegrityError, match="exactly one result"):
        with db.begin_nested():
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
            db.execute(text("SET CONSTRAINTS retained_execution_result IMMEDIATE"))


def test_published_graph_cannot_be_extended_or_truncated(retained_graph):
    db, rows = retained_graph
    manifest, _, _ = publish_graph(db, rows)
    with pytest.raises(IntegrityError, match="atomically"):
        with db.begin_nested():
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
            db.flush()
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
        "UPDATE scientific_storage_reservations SET remaining_bytes=remaining_bytes+1",
    ):
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.execute(text(statement))
                db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    foreign = Workspace(id=uuid4(), slug=str(uuid4()), name="Foreign retained workspace")
    db.add(foreign)
    db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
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
            db.flush()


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
