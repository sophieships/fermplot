"""Linux-only retained restore rehearsal phases, invoked by the guarded retained restore Make target."""

import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core import capabilities
from app.core.auth import get_current_actor, resolve_workspace_context
from app.core.tokens import issue_access_token
from app.db import retained_backup, retained_storage
from app.db.retained_linux import ROOT, run_linux, translated_url
from app.db.retained_restore import database_address, restore_bundle, write_destination_measurement
from app.db.seeds.runner import seed_development, seed_metrics
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.db.test_database import (
    create_test_database,
    drop_disposable_databases,
    validate_test_database_environment,
)
from app.models.domain import (
    Acquisition,
    ArtifactMaterialization,
    AssayResult,
    Board,
    DataSource,
    ReportExportFile,
    ReportExportRequest,
    ReportPublicationItem,
    Sample,
    ScreeningImportBatch,
    ScreeningImportItem,
    IngestionJob,
    Measurement,
    MeasurementType,
    Run,
    ScientificInputManifest,
    ScientificStorageReservation,
    Unit,
    UnitAlias,
    UploadedFile,
    User,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.retained_storage_configuration import RestoreBindingPlan, RetainedStoragePlan
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.retained_backup import (
    MANIFEST_NAME,
    RetainedBackupError,
    iterate_inventory,
    read_bundle_manifest,
)
from tests.retained_replay import replay_retained_scalar
from app.services.report_publications import load_publication_manifest
from app.services.screening_imports import read_retained_source
from app.services.artifact_canonical import payload_digest
from app.services.initiating_authority import initiating_authority_fields
from app.workers.export_control import load_manifest, finalize_attempt
from app.services.retained_restore import restore_files
from app.services.retained_storage import (
    RetainedStorageError,
    abandon_retained_upload,
    reserve_retained_upload,
    reserve_scientific_storage,
    retained_file_exclusion,
)
from app.services.retained_storage_operations import document_digest
from app.services.sessions import start_session
from app.workers.ingestion import IngestionWorker, enqueue_ingestion_job, enqueue_reprocess_job
from tests.retained_execution_fixtures import prepare, publish

EVIDENCE = Path("/evidence")
WORKSPACE = DEVELOPMENT_SANDBOX_ID


def write_json(path: Path, value) -> None:
    """Write new private JSON evidence without overwriting an existing file."""
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, indent=2, sort_keys=True)
    path.chmod(0o600)


def call_cli(module, arguments) -> None:
    """Run an operator entry point and restore its original command-line arguments."""
    previous = sys.argv
    try:
        sys.argv = [module.__name__, *arguments]
        assert module.main() == 0
    finally:
        sys.argv = previous


def authenticated_actor(engine, token, workspace=WORKSPACE):
    """Resolve a current session token into the requested workspace principal."""
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)})
    with Session(engine) as db:
        actor = get_current_actor(request, x_api_key=None, authorization=f"Bearer {token}", db=db)
        assert actor.credential_type == "session" and actor.session_id is not None
        return resolve_workspace_context(db, actor, str(workspace))


def lock_identity(root: Path) -> dict:
    """Capture lock-file identities while holding whole-volume exclusion."""
    with retained_file_exclusion(root, whole_volume=True):
        directory = root.parent / (
            ".fermplot-evidence-locks-" + hashlib.sha256(str(root).encode()).hexdigest()
        )
        locks = [
            {"path": str(path), "device": path.stat().st_dev, "inode": path.stat().st_ino}
            for path in directory.iterdir()
            if path.is_file()
        ]
        assert locks and all(item["device"] == root.stat().st_dev for item in locks)
        return {"root": str(root), "device": root.stat().st_dev, "locks": locks}


def publish_release_evidence(engine, token, root, run_id, metric_id, unit_id):
    # HTTP route imports create the upload root; the initializer must first prove it empty.
    """Publish screening, artifact and export evidence through the authenticated routes."""
    from app.main import app
    from tests.artifact_fixtures import (
        _timeseries_spec,
    )
    from tests.report_publication_fixtures import (
        BOARD,
        _artifact,
        _pin,
        _place,
        _published,
    )
    from tests.report_export_fixtures import (
        register_worker,
    )
    from tests.export_control_fixtures import (
        _claim,
        _attach,
    )
    from tests.screening_fixtures import (
        _study, _mapping, _preview, _commit, _culture_csv, _assay_csv,
        _counts as screening_counts, _publish as publish_screening,
    )

    for capability in ("planning", "artifacts", "reports", "screening"):
        os.environ[f"FEATURE_{capability.upper()}_ENABLED"] = "true"
    capabilities.IMPLEMENTED_CAPABILITIES |= frozenset(
        {"planning", "artifacts", "reports", "screening"}
    )
    catalogue = {"metric_id": metric_id, "unit_id": unit_id}
    with TestClient(app, headers={
        "Authorization": f"Bearer {token}", "X-Workspace-ID": str(WORKSPACE)
    }) as client:
        experiment_id = _study(engine, placements=["P1/A01", "P1/A02"])
        csv_bytes = _culture_csv(["A01", "A02"]).encode()
        preview = _preview(client, experiment_id, csv_bytes.decode(), _mapping(catalogue))
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert (body["problem_total"], body["row_count"]) == (0, 2)
        accepted = _commit(client, body)
        assert accepted.status_code == 202, accepted.text
        assert publish_screening(engine).state == "published"
        batch_id = UUID(body["batch_id"])
        with Session(engine) as db:
            batch = db.get_one(ScreeningImportBatch, batch_id)
            assert batch.result_manifest["counts"] == {
                "rows": 2, "runs_created": 2, "runs_affected": 2,
                "samples": 2, "acquisitions": 2, "assay_results": 2,
            }
            items = list(db.scalars(select(ScreeningImportItem).where(
                ScreeningImportItem.batch_id == batch_id
            ).order_by(ScreeningImportItem.source_row_number)))
            for item, value in zip(items, (0.10, 0.11), strict=True):
                result = db.scalars(select(AssayResult).where(
                    AssayResult.run_id == item.published_run_id
                )).one()
                assert result.value_numeric == value
            upload = db.get_one(UploadedFile, batch.uploaded_file_id)
            assert (root / upload.file_path).read_bytes() == csv_bytes
            assert batch.file_sha256 == hashlib.sha256(csv_bytes).hexdigest()
            culture_sample_id = items[0].published_sample_id
            culture_run_id = items[0].published_run_id
            culture_acquisition_id = items[0].published_acquisition_id
            db.add(Board(
                id=BOARD, workspace_id=WORKSPACE, title="Synthetic restore edition",
                mode="document", state="active", record_revision=1, item_count=0,
                **initiating_authority_fields(authenticated_actor(engine, token)),
            ))
            db.commit()
        assay_csv = _assay_csv([
            ("S-0", "A01", "restore-r1", "0.21"),
            ("S-0", "A02", "restore-r2", "0.23"),
        ])
        assay_preview = _preview(
            client, experiment_id, assay_csv, _mapping(catalogue, mode="sample_assay:v1")
        )
        assert assay_preview.status_code == 200, assay_preview.text
        assay_body = assay_preview.json()
        assert (assay_body["problem_total"], assay_body["row_count"]) == (0, 2), assay_body
        assay_accepted = _commit(client, assay_body, key="restore-assay-commit")
        assert assay_accepted.status_code == 202, assay_accepted.text
        assert publish_screening(engine).state == "published"
        assay_batch_id = UUID(assay_body["batch_id"])
        assert dict(screening_counts(engine, experiment_id)) == {
            "runs": 2, "samples": 2, "results": 4, "acquisitions": 4,
            "sources": 3, "bindings": 2,
        }
        with Session(engine) as db:
            assay_items = list(db.scalars(select(ScreeningImportItem).where(
                ScreeningImportItem.batch_id == assay_batch_id
            ).order_by(ScreeningImportItem.source_row_number)))
            assert {item.published_sample_id for item in assay_items} == {
                culture_sample_id
            }
            assert {item.published_run_id for item in assay_items} == {culture_run_id}
            assert len({item.published_acquisition_id for item in assay_items}) == 2
            assert culture_acquisition_id not in {
                item.published_acquisition_id for item in assay_items
            }
            for item, value, replicate in zip(
                assay_items, (0.21, 0.23), ("restore-r1", "restore-r2"), strict=True
            ):
                result = db.scalars(select(AssayResult).where(
                    AssayResult.acquisition_id == item.published_acquisition_id
                )).one()
                acquisition = db.get_one(Acquisition, item.published_acquisition_id)
                assert result.value_numeric == value
                assert acquisition.technical_replicate_label == replicate
        study = SimpleNamespace(client=client, run_ids=[run_id], catalogue=catalogue)
        artifact, head = _artifact(study, _timeseries_spec(study))
        assert head["payload"]["retained_point_count"] == 2
        assert len(head["payload"]["series"]) == 1
        assert head["payload"]["series"][0]["values"] == [1.0, 3.0]
        assert head["payload"]["series"][0]["times"] == [0.0, 1.0]
        assert head["payload"]["series"][0]["unit"] == "g/L"
        pins = [_pin("chart", artifact, head)]
        _place(study, pins)
        publication = _published(study, pins)
        publication_id = UUID(publication.json()["result"]["id"])
        register_worker(engine)
        export_ids = []
        for export_format in ("html", "pdf"):
            enqueued = client.post(
                f"/api/report-publications/{publication_id}/exports",
                headers={"Idempotency-Key": str(uuid4()), "If-Match": publication.headers["ETag"]},
                json={"format": export_format},
            )
            assert enqueued.status_code == 202, enqueued.text
            export_id = UUID(enqueued.json()["result"]["id"])
            export_ids.append(export_id)
            with Session(engine) as db:
                claim = _claim(db)
                assert claim is not None and claim.request_id == export_id
                manifest = load_manifest(db, claim)
                # Restore proves stored bytes; Chromium rendering has its own containment gate.
                content = (
                    "<!doctype html><title>Synthetic restore byte fixture</title><pre>"
                    + manifest.model_dump_json() + "</pre>"
                ).encode()
                if export_format == "pdf":
                    content = b"%PDF-1.7\n% Synthetic restore attachment, not renderer output\n" + content
                _attach(db, claim, manifest, content)
                assert finalize_attempt(
                    db, request_id=export_id, attempt_id=claim.attempt_id, token=claim.token,
                    code="rendered", exit_confirmed=True,
                ) == "succeeded"
                db.commit()
            for _ in range(2):
                download = client.get(f"/api/report-exports/{export_id}/content")
                assert download.status_code == 200, download.text
                assert download.content == content
    return [
        release_evidence(engine, root, publication_id, export_id, retained_batch_id)
        for export_id, retained_batch_id in zip(export_ids, (batch_id, assay_batch_id), strict=True)
    ]


def release_evidence(engine, root, publication_id, export_id, batch_id):
    """Validate and describe the stored publication, export and screening evidence."""
    with Session(engine) as db:
        manifest = load_publication_manifest(db, WORKSPACE, publication_id)
        assert manifest is not None
        request = db.get_one(ReportExportRequest, export_id)
        output = db.get_one(ReportExportFile, request.output_id)
        assert request.workspace_id == output.workspace_id == manifest.workspace_id == WORKSPACE
        assert request.publication_id == output.publication_id == publication_id
        assert request.state == "succeeded"
        assert request.manifest_hash == output.manifest_hash
        assert output.sha256 == hashlib.sha256(output.content).hexdigest()
        assert output.byte_length == len(output.content)
        pins = list(db.scalars(select(ReportPublicationItem).where(
            ReportPublicationItem.publication_id == publication_id
        ).order_by(ReportPublicationItem.ordinal)))
        assert len(pins) == len(manifest.items) == 1
        for pin, item in zip(pins, manifest.items, strict=True):
            materialization = db.get_one(ArtifactMaterialization, pin.materialization_id)
            assert materialization.workspace_id == pin.workspace_id == WORKSPACE
            assert materialization.artifact_id == pin.artifact_id == item.artifact_id
            assert materialization.version_id == pin.version_id == item.version_id
            assert materialization.input_manifest_id == pin.input_manifest_id
            assert materialization.payload == item.payload.model_dump(mode="json")
            assert pin.payload_hash == item.payload_hash == payload_digest(item.payload.model_dump(mode="json"))
        batch = db.get_one(ScreeningImportBatch, batch_id)
        assert batch.workspace_id == WORKSPACE and batch.state == "published"
        upload = db.get_one(UploadedFile, batch.uploaded_file_id)
        source_bytes = read_retained_source(db, batch)
        assert source_bytes == (root / upload.file_path).read_bytes()
        assert upload.workspace_id == WORKSPACE
        assert batch.file_sha256 == hashlib.sha256(source_bytes).hexdigest()
        assert batch.byte_length == len(source_bytes)
        items = list(db.scalars(select(ScreeningImportItem).where(
            ScreeningImportItem.batch_id == batch_id
        ).order_by(ScreeningImportItem.source_row_number)))
        assert len(items) == 2
        rows = []
        for item in items:
            run = db.get_one(Run, item.published_run_id)
            source = db.get_one(DataSource, item.published_data_source_id)
            sample = db.get_one(Sample, item.published_sample_id)
            acquisition = db.get_one(Acquisition, item.published_acquisition_id)
            result = db.scalars(select(AssayResult).where(
                AssayResult.acquisition_id == acquisition.id
            )).one()
            assert item.workspace_id == run.workspace_id == source.workspace_id == WORKSPACE
            assert acquisition.workspace_id == WORKSPACE
            assert source.uploaded_file_id == upload.id and source.checksum == batch.file_sha256
            assert source.run_id == sample.run_id == acquisition.run_id == result.run_id == run.id
            assert result.sample_id == sample.id
            assert result.acquisition_id == acquisition.id
            assert result.data_source_id == source.id
            rows.append({
                model.__tablename__: {column.key: getattr(row, column.key)
                                      for column in model.__mapper__.column_attrs}
                for model, row in ((ScreeningImportItem, item), (Run, run), (DataSource, source),
                                   (Sample, sample), (Acquisition, acquisition), (AssayResult, result))
            })
        evidence = {
            "publication_id": publication_id, "export_id": export_id, "batch_id": batch_id,
            "manifest": manifest.model_dump(mode="json"),
            "pins": [{column.name: getattr(pin, column.name)
                      for column in ReportPublicationItem.__table__.columns} for pin in pins],
            "export": {column.name: getattr(output, column.name)
                       for column in ReportExportFile.__table__.columns if column.name != "content"},
            "export_content_hex": output.content.hex(),
            "export_fixture": "synthetic attached HTML/PDF bytes; not Chromium rendering evidence",
            "batch": {column.name: getattr(batch, column.name)
                      for column in ScreeningImportBatch.__table__.columns},
            "screening_source_hex": source_bytes.hex(), "screening_rows": rows,
        }
        return json.loads(json.dumps(evidence, default=str))


def source_phase(window: int) -> None:
    """Build retained evidence on Linux and back up its database and files."""
    config = validate_test_database_environment()
    assert platform.system() == "Linux"
    root = Path(ROOT)
    root.mkdir(parents=True, exist_ok=True)
    assert not any(root.iterdir())
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True, timeout=120)
    engine = create_engine(config.migration_database_url)
    try:
        with Session(engine) as db:
            server_version = int(db.execute(text("SHOW server_version_num")).scalar_one())
            assert 160000 <= server_version < 170000
            seed_metrics(db)
            seed_development(db)
            metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
            metric.is_reviewed = True
            metric.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
            user = db.get(User, DEVELOPER_USER_ID)
            session, _ = start_session(db, user, request=None)
            token = issue_access_token(user.id, session_id=session.id, ttl=timedelta(hours=1))
            metric_id, unit_id = metric.id, metric.default_unit_id
            run = Run(
                id=uuid4(),
                workspace_id=WORKSPACE,
                name="Linux restore synthetic CSV",
                origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
                origin_kind="declared",
            )
            db.add(run)
            db.flush()
            run_id, source_id = run.id, uuid4()
            path = root / str(source_id) / "input.csv"
            path.parent.mkdir()
            path.write_text("Time (h),Glucose (g/L)\n0,1\n1,3\n", encoding="utf-8")
            upload = UploadedFile(
                id=uuid4(),
                workspace_id=WORKSPACE,
                filename=path.name,
                file_path=str(path),
                file_size=path.stat().st_size,
                status="processing",
            )
            db.add(upload)
            db.flush()
            db.add(
                DataSource(
                    id=source_id,
                    workspace_id=WORKSPACE,
                    run_id=run.id,
                    uploaded_file_id=upload.id,
                    source_type="csv_upload",
                    source_kind="timeseries",
                    source_name=path.name,
                    checksum=hashlib.sha256(path.read_bytes()).hexdigest(),
                )
            )
            db.flush()
            job = enqueue_ingestion_job(
                db,
                file_path=str(path),
                data_source_id=str(source_id),
                run_id=str(run.id),
                timezone_name="UTC",
                actor="Synthetic restore rehearsal",
                workspace_id=WORKSPACE,
            )
            job_id = job.id
            db.commit()
        with Session(engine) as db:
            completed = IngestionWorker(db, worker_id="retained-restore-source").run_once()
            assert isinstance(completed, IngestionJob) and completed.id == job_id
            assert completed.status == "completed", completed.error_message
        actor = authenticated_actor(engine, token)
        os.environ["FEATURE_RESPONSES_ENABLED"] = "true"
        capabilities.IMPLEMENTED_CAPABILITIES |= frozenset({"responses"})
        with pytest.raises(RetainedStorageError, match="unconfigured"):
            reserve_scientific_storage(
                engine,
                actor,
                request_id=uuid4(),
                attempt_id=uuid4(),
                max_bytes=1024,
                storage_root=root,
            )
        call_cli(
            retained_storage,
            ["--workspace", str(WORKSPACE), "--output", str(EVIDENCE / "measurement")],
        )
        template = json.loads((EVIDENCE / "measurement" / "plan-template.json").read_text())
        fixture_allowance = 4 * max(8 * 1024**2, path.stat().st_size)
        template.update(
            minimum_free_bytes=1024**2,
            retained_limit_bytes=fixture_allowance,
            rationale="Synthetic two-row restore fixture; 32 MiB includes full retained-input metadata",
        )
        storage_plan = RetainedStoragePlan.model_validate_json(json.dumps(template))
        plan_path = EVIDENCE / "approved-synthetic-capacity.json"
        write_json(plan_path, storage_plan.model_dump(mode="json"))
        call_cli(
            retained_storage,
            [
                "--workspace",
                str(WORKSPACE),
                "--apply",
                str(plan_path),
                "--expected-digest",
                document_digest(storage_plan),
                "--actor",
                "Synthetic rehearsal",
                "--reason",
                storage_plan.rationale,
            ],
        )
        with pytest.raises(RetainedStorageError, match="exhausted"):
            reserve_scientific_storage(
                engine,
                actor,
                request_id=uuid4(),
                attempt_id=uuid4(),
                max_bytes=fixture_allowance + 1,
                storage_root=root,
            )
        with Session(engine) as db:
            snapshot = catalogue_snapshot(
                list(db.scalars(select(MeasurementType))),
                list(db.scalars(select(Unit))),
                list(db.scalars(select(UnitAlias))),
            )
            plan = PilotCataloguePlan.model_validate(
                {
                    "schema_version": 1,
                    "expected_catalogue_digest": snapshot["catalogue_digest"],
                    "reviewer": "Synthetic restore fixture",
                    "reviewed_at": datetime.now(timezone.utc),
                    "metrics": [
                        {
                            "metric_id": metric_id,
                            "canonical_unit_id": unit_id,
                            "dimensionless": False,
                            "source_unit_ids": [unit_id],
                            "rationale": "Explicit authored CSV g/L identity",
                            "conversions": [],
                        }
                    ],
                }
            )
            original_ids = set(
                db.scalars(select(Measurement.id).where(Measurement.run_id == run_id))
            )
            original_revision = db.get(Run, run_id).data_revision
        fixture = SimpleNamespace(
            engine=engine,
            actor=actor,
            root=root,
            run_id=run_id,
            plan=plan,
            spec=ScientificSpecV1.model_validate(
                {
                    "input": {"metric_id": metric_id, "source_kind": "measurements"},
                    "calculation": {"method": "sample_mean:v1"},
                    "output": {"unit_id": unit_id},
                }
            ),
        )
        prepared, guard = prepare(fixture)
        assert prepared.context.result.value == 2
        published = publish(fixture, prepared, guard)
        assert published.generation_matches and guard.fenced
        release = publish_release_evidence(
            engine, token, root, run_id, metric_id, unit_id
        )
        with Session(engine) as db:
            reprocess = enqueue_reprocess_job(
                db,
                data_source_id=str(source_id),
                actor="Synthetic restore rehearsal",
                workspace_id=WORKSPACE,
            )
            reprocess_id = reprocess.id
            db.commit()
        with Session(engine) as db:
            completed = IngestionWorker(db, worker_id="retained-restore-reprocess").run_once()
            assert isinstance(completed, IngestionJob) and completed.id == reprocess_id
            assert completed.status == "completed", completed.error_message
            assert db.get(Run, run_id).data_revision > original_revision
            current_ids = set(
                db.scalars(select(Measurement.id).where(Measurement.run_id == run_id))
            )
            assert current_ids and original_ids.isdisjoint(current_ids)
            db.get(
                MeasurementType, metric_id
            ).name = "Current catalogue changed after retained publication"
            db.commit()
        unknown = reserve_retained_upload(
            engine, workspace_id=WORKSPACE, request_id=uuid4(), max_bytes=4096, storage_root=root
        )
        abandoned = reserve_retained_upload(
            engine, workspace_id=WORKSPACE, request_id=uuid4(), max_bytes=4096, storage_root=root
        )
        abandon_retained_upload(engine, abandoned, cleaned_paths=(), storage_root=root)
        with Session(engine) as db:
            reservations = {
                str(row.id): {"state": row.state, "remaining_bytes": row.remaining_bytes}
                for row in db.scalars(select(ScientificStorageReservation))
            }
            assert reservations[str(unknown)] == {"state": "active", "remaining_bytes": 4096}
        write_json(
            EVIDENCE / "expected.json",
            {
                "release_evidence": release,
                "execution_id": str(published.execution_id),
                "run_id": str(run_id),
                "result_id": str(published.result_id),
                "manifest_id": str(published.manifest_id),
                "result": prepared.context.result.model_dump(mode="json"),
                "root_sha256": prepared.root_sha256,
                "original_revision": original_revision,
                "reservations": reservations,
                "source_volume": lock_identity(root),
                "postgres_server_version_num": server_version,
                "python": platform.python_version(),
                "implementation": platform.python_implementation(),
                "original_measurement_ids": sorted(map(str, original_ids)),
            },
        )
        (EVIDENCE / "session-token").write_text(token, encoding="utf-8")
        (EVIDENCE / "session-token").chmod(0o600)
        failed = EVIDENCE / "interrupted-bundle"
        with (EVIDENCE / "interrupted-backup.log").open("xb") as log:
            interrupted = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "app.db.retained_backup",
                    "--output",
                    str(failed),
                    "--window-seconds",
                    "10",
                    "--external-client",
                ],
                input=b"",
                stdout=log,
                stderr=log,
                timeout=20,
            )
        assert interrupted.returncode != 0 and not (failed / MANIFEST_NAME).exists()
        call_cli(
            retained_backup,
            [
                "--output",
                str(EVIDENCE / "bundle"),
                "--window-seconds",
                str(window),
                "--external-client",
            ],
        )
    finally:
        engine.dispose()


def restore_phase(window: int) -> None:
    """Restore into an isolated destination and verify replay and access refusals."""
    assert platform.system() == "Linux"
    config = validate_test_database_environment()
    blocked_database = os.environ["RETAINED_BLOCKED_SOURCE_DATABASE"]
    blocked = make_url(config.migration_database_url).set(
        drivername="postgresql", database=blocked_database
    )
    with pytest.raises(psycopg.OperationalError) as unavailable:
        psycopg.connect(blocked.render_as_string(hide_password=False), connect_timeout=5)
    assert f'database "{blocked_database}" is not currently accepting connections' in str(
        unavailable.value
    )
    maintenance = make_url(config.migration_database_url).set(
        drivername="postgresql", database="postgres"
    )
    with psycopg.connect(
        maintenance.render_as_string(hide_password=False), connect_timeout=5
    ) as admin:
        assert admin.execute(
            "SELECT datallowconn FROM pg_database WHERE datname = %s", (blocked_database,)
        ).fetchone() == (False,)
    expected = json.loads((EVIDENCE / "expected.json").read_text())
    bundle, root = EVIDENCE / "bundle", Path(ROOT)
    root.mkdir(parents=True, exist_ok=True)
    manifest = read_bundle_manifest(bundle)
    assert expected["source_volume"]["device"] != root.stat().st_dev
    assert manifest["storage_root"] == str(root)
    destination_address = database_address(make_url(config.migration_database_url))
    write_destination_measurement(
        manifest,
        destination_root=root,
        destination_address=destination_address,
        output=EVIDENCE / "destination-measurement",
    )
    template = json.loads(
        (EVIDENCE / "destination-measurement" / "binding-template.json").read_text()
    )
    template.update(
        minimum_free_bytes=1024**2, rationale="Bounded nondurable Linux tmpfs restore proof"
    )
    plan = RestoreBindingPlan.model_validate_json(json.dumps(template))
    write_json(EVIDENCE / "approved-synthetic-restore.json", plan.model_dump(mode="json"))
    report = restore_bundle(
        config,
        bundle=bundle,
        destination_root=root,
        binding=(plan, document_digest(plan)),
        actor="Synthetic rehearsal",
        reason=plan.rationale,
        docker=None,
        window_seconds=window,
        external_client=True,
        client_directory=EVIDENCE / "restore-client",
    )
    assert report["capacity_binding"]["devices_differ"]
    assert (
        report["restore_toc_digest"]
        == hashlib.sha256((EVIDENCE / "restore-client" / "restore.list").read_bytes()).hexdigest()
    )
    engine = create_engine(config.migration_database_url)
    try:
        token = (EVIDENCE / "session-token").read_text()
        actor = authenticated_actor(engine, token)
        from app.main import app

        releases = expected["release_evidence"]
        for release in releases:
            assert release_evidence(
                engine, root, UUID(release["publication_id"]), UUID(release["export_id"]),
                UUID(release["batch_id"]),
            ) == release
        with TestClient(app, headers={
            "Authorization": f"Bearer {token}", "X-Workspace-ID": str(WORKSPACE)
        }) as client:
            for release in releases:
                for _ in range(2):
                    download = client.get(f"/api/report-exports/{release['export_id']}/content")
                    assert download.status_code == 200, download.text
                    assert download.content.hex() == release["export_content_hex"]
        execution_id = UUID(expected["execution_id"])
        with Session(engine) as db:
            assert (
                db.get(Run, UUID(expected["run_id"])).data_revision > expected["original_revision"]
            )
            assert not set(map(str, db.scalars(select(Measurement.id)))).intersection(
                expected["original_measurement_ids"]
            )
            reservations = {
                str(row.id): {"state": row.state, "remaining_bytes": row.remaining_bytes}
                for row in db.scalars(select(ScientificStorageReservation))
            }
            assert reservations == expected["reservations"]
            retained = db.get(ScientificInputManifest, UUID(expected["manifest_id"]))
            assert retained.root_sha256 == expected["root_sha256"]
        statements = []

        def forbid_live(_connection, _cursor, statement, *_arguments):
            lowered = statement.lower()
            forbidden = (
                "measurements",
                "measurements_normalized",
                "measurements_raw",
                "units",
                "unit_aliases",
                "measurement_types",
                "run_events",
                "process_phases",
                "assay_results",
                "samples",
            )
            assert not any(
                re.search(r"\b(?:from|join)\s+(?:public\.)?" + table + r"\b", lowered)
                for table in forbidden
            ), "retained replay read a live scientific table"
            statements.append(lowered)

        event.listen(engine, "before_cursor_execute", forbid_live)
        try:
            result = replay_retained_scalar(
                engine, actor, execution_id, storage_root=root, checkpoint=lambda: None
            )
            assert result.model_dump(mode="json") == expected["result"]
        finally:
            event.remove(engine, "before_cursor_execute", forbid_live)
        with Session(engine) as db:
            other = Workspace(
                id=uuid4(),
                slug=f"restore-nonmember-{uuid4().hex[:8]}",
                name="Restore nonmember fixture",
                status="active",
            )
            db.add(other)
            db.commit()
            other_id = other.id
        with pytest.raises(HTTPException) as nonmember:
            authenticated_actor(engine, token, other_id)
        assert nonmember.value.status_code == 404
        with Session(engine) as db:
            member = db.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == WORKSPACE,
                    WorkspaceMembership.user_id == actor.id,
                )
            )
            member.is_active = False
            db.commit()
        with pytest.raises(HTTPException) as revoked_member:
            replay_retained_scalar(
                engine, actor, execution_id, storage_root=root, checkpoint=lambda: None
            )
        assert revoked_member.value.status_code == 404
        with Session(engine) as db:
            member = db.scalar(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == WORKSPACE,
                    WorkspaceMembership.user_id == actor.id,
                )
            )
            member.is_active = True
            db.get(UserSession, actor.session_id).revoked_at = datetime.now(timezone.utc)
            db.commit()
        with pytest.raises(HTTPException) as revoked_session:
            replay_retained_scalar(
                engine, actor, execution_id, storage_root=root, checkpoint=lambda: None
            )
        assert revoked_session.value.status_code == 401
        with Session(engine) as db, pytest.raises(DBAPIError):
            db.execute(
                text(
                    "UPDATE retained_storage_capacity "
                    "SET volume_device = volume_device + 1 WHERE id = 1"
                )
            )
            db.commit()
        report.update(
            {
                "release_evidence_exact": True,
                "release_export_fixture": release["export_fixture"],
                "restored_export_downloads": 4,
                "restored_screening_rows": 4,
                "replay": "exact typed outcome",
                "live_scientific_queries": 0,
                "authority_queries": len(statements),
                "reservations_exact": True,
                "revoked_session_status": 401,
                "revoked_membership_status": 404,
                "nonmember_status": 404,
                "device_update_rejected": True,
                "destination_volume": lock_identity(root),
                "filesystem": "tmpfs (nondurable fixture)",
            }
        )
        negative_bundle_checks(bundle, manifest)
        write_json(EVIDENCE / "restore-proof.json", report)
    finally:
        engine.dispose()


def negative_bundle_checks(bundle, manifest) -> None:
    """Verify that damaged or incomplete bundles cannot restore retained files."""
    selected = next(iterate_inventory(bundle))
    for damage in ("missing", "corrupt", "dump"):
        with tempfile.TemporaryDirectory(dir=EVIDENCE) as scratch:
            copy = Path(scratch) / "bundle"
            shutil.copytree(bundle, copy)
            if damage == "dump":
                (copy / "database.dump").write_bytes(b"damaged archive")
                with pytest.raises(RetainedBackupError):
                    read_bundle_manifest(copy)
            else:
                source = copy / "files" / selected.key
                if damage == "missing":
                    source.unlink()
                else:
                    source.write_bytes(b"corrupt retained input")
                destination = Path(scratch) / "root"
                destination.mkdir()
                with pytest.raises((RetainedBackupError, RetainedStorageError, FileNotFoundError)):
                    restore_files(
                        copy,
                        destination,
                        expected_count=manifest["files"]["count"],
                        checkpoint=lambda: None,
                    )


def launch(args) -> None:
    """Run source and restore containers against uniquely owned disposable resources."""
    config = validate_test_database_environment()
    run_id = uuid4().hex[:12]
    source = config.for_sibling_database(f"{config.target.database}_{run_id}_source")
    destination = config.for_sibling_database(f"{config.target.database}_{run_id}_restore")
    evidence = args.evidence.resolve()
    evidence.mkdir(mode=0o700, parents=True, exist_ok=False)
    source_volume = f"fermplot-retained-source-{run_id}"
    created_source = created_volume = False
    completed = False
    source_connections_disabled = False
    secret = secrets.token_hex(32)
    began = monotonic()
    try:
        created_source = create_test_database(source)
        if not created_source:
            raise RuntimeError("owned source database already exists")
        existing_volume = subprocess.run(
            [
                "docker",
                "volume",
                "ls",
                "--filter",
                f"name=^{source_volume}$",
                "--format",
                "{{.Name}}",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout.strip()
        if existing_volume:
            raise RuntimeError("invocation volume name already exists")
        subprocess.run(
            [
                "docker",
                "volume",
                "create",
                "--label",
                f"fermplot.retained.owner={run_id}",
                source_volume,
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        created_volume = True
        common = dict(
            evidence=evidence,
            app_image=args.app_image,
            pg_image=args.pg_image,
            network=args.network,
            window_seconds=args.window_seconds,
            source_tree=Path(__file__).resolve().parents[1],
        )

        def environment(target):
            values = {
                key: translated_url(value, args.database_host)
                for key, value in target.child_environment({}).items()
            }
            return {
                **values,
                "AUTH_MODE": "jwt",
                "JWT_SECRET": secret,
                "WORKSPACE_ENFORCEMENT_ENABLED": "true",
                "ENV": "development",
            }

        run_linux(
            module="scripts.retained_restore_rehearsal",
            arguments=["initialize"],
            environment={
                **environment(source),
                "RETAINED_UID": str(os.getuid()),
                "RETAINED_GID": str(os.getgid()),
            },
            storage_volume=source_volume,
            tmpfs=False,
            **common,
        )
        source_report = run_linux(
            module="scripts.retained_restore_rehearsal",
            arguments=["source", "--window-seconds", str(args.window_seconds)],
            environment=environment(source),
            storage_volume=source_volume,
            tmpfs=False,
            **common,
        )
        admin = make_url(source.migration_database_url).set(
            drivername="postgresql", database="postgres"
        )
        with psycopg.connect(
            admin.render_as_string(hide_password=False), autocommit=True
        ) as connection:
            connection.execute(
                sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(
                    sql.Identifier(source.target.database)
                )
            )
            source_connections_disabled = True
            connection.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s",
                (source.target.database,),
            )
        restore_report = run_linux(
            module="scripts.retained_restore_rehearsal",
            arguments=["restore", "--window-seconds", str(args.window_seconds)],
            environment={
                **environment(destination),
                "RETAINED_BLOCKED_SOURCE_DATABASE": source.target.database,
            },
            storage_volume=None,
            tmpfs=True,
            **common,
        )
        assert source_report["app_image_id"] == restore_report["app_image_id"]
        assert source_report["pg_image_id"] == restore_report["pg_image_id"]
        result = {
            "source_database": source.target.database,
            "destination_database": destination.target.database,
            "source_connections_disabled_before_restore": True,
            "source": source_report,
            "restore": restore_report,
            "elapsed_seconds": round(monotonic() - began, 3),
            "result": "PASS",
            "filesystem_evidence": "Linux tmpfs; not durable server rehearsal",
        }
        completed = True
    finally:
        if completed:
            drop_disposable_databases(config, [source.target.database, destination.target.database])
            if created_volume:
                subprocess.run(
                    ["docker", "volume", "rm", source_volume],
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
        else:
            write_json(
                evidence / "failed-resources.json",
                {
                    "source_database_created": source.target.database if created_source else None,
                    "possible_restore_database": destination.target.database,
                    "source_volume_created": source_volume if created_volume else None,
                    "source_allow_connections": not source_connections_disabled,
                    "source_connections_disabled_for_restore": source_connections_disabled,
                    "status": "failed; evidence and owned resources preserved",
                },
            )

    write_json(evidence / "linux-rehearsal.json", result)


def main() -> int:
    """Dispatch a guarded Linux retained-evidence rehearsal phase."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["launch", "initialize", "source", "restore"])
    parser.add_argument("--window-seconds", type=int, default=600)
    parser.add_argument("--app-image")
    parser.add_argument("--pg-image", default="postgres:16-alpine")
    parser.add_argument("--network", default="bridge")
    parser.add_argument("--database-host", default="host.docker.internal")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    if args.phase == "launch":
        if args.app_image is None or args.evidence is None:
            parser.error("launch requires --app-image and a new --evidence directory")
        launch(args)
    elif args.phase == "initialize":
        assert platform.system() == "Linux"
        parent = Path(ROOT).parent
        assert not any(parent.iterdir()), "only initialize this invocation's empty volume"
        root = Path(ROOT)
        root.mkdir()
        uid, gid = int(os.environ["RETAINED_UID"]), int(os.environ["RETAINED_GID"])
        os.chown(root, uid, gid)
        os.chown(parent, uid, gid)
    elif args.phase == "source":
        source_phase(args.window_seconds)
    else:
        restore_phase(args.window_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
