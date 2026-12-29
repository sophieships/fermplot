"""Integration tests for superseded generation retention, export, download, and migration 0185."""

from __future__ import annotations

import gzip
import json
import zipfile
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError

from app.core.digests import sha256_hex
from app.db.database import SessionLocal
from app.models.domain import (
    AuditAction,
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    TargetType,
    Workspace,
)
from app.portable.fermplot.workspace_bundle import verify_workspace_bundle
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.superseded_snapshots import (
    SUPERSEDED_SNAPSHOT_FORMAT,
    capture_superseded_generation_snapshots,
    read_superseded_snapshot_records,
    resolve_superseded_snapshot_path,
    superseded_snapshot_storage_key,
)
from app.workers.ingestion import IngestionWorker
from tests import unit_resolution_support as support
from tests.factories.users import commit_membership, commit_user, session_authorization
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def _ingest_and_reprocess(client, monkeypatch, tmp_path):
    auth = support.prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"Authorization": auth, "X-Workspace-ID": str(support.INGEST_WORKSPACE_ID)}
    run_id = support.create_run("Superseded Snapshot Run")
    ingested = support.ingest(
        client,
        auth,
        "retention.csv",
        "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )
    source_id = UUID(ingested["data_source_id"])
    prior_job_id = UUID(ingested["id"])

    with SessionLocal() as db:
        original_channels = (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.ingestion_job_id == prior_job_id)
            .order_by(
                MeasurementChannel.acquisition_source_segment_id,
                MeasurementChannel.chunk_no,
                MeasurementChannel.id,
            )
            .all()
        )
        original_summary = [
            (
                ch.column_name,
                list(ch.time_hours),
                list(ch.value),
                list(ch.row_index),
                ch.point_count,
            )
            for ch in original_channels
        ]

    # Edit a mapping unit before reprocessing so the new generation differs from the prior one.
    ph_mapping = support.mapping_for(run_id, "pH")
    edit = client.patch(
        f"/api/metric-mappings/{ph_mapping.id}",
        json={"unit_symbol": "g/L"},
        headers=support.keyed(headers),
    )
    assert edit.status_code == 200, edit.text

    reprocess = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=support.keyed(headers),
    )
    assert reprocess.status_code == 202, reprocess.text
    new_job_id = UUID(reprocess.json()["id"])

    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    return headers, UUID(str(run_id)), source_id, prior_job_id, new_job_id, original_summary


def test_reprocess_captures_snapshot_and_keeps_live_table_current_only(
    client, requires_postgres, monkeypatch, tmp_path
):
    headers, run_id, source_id, prior_job_id, new_job_id, original_summary = _ingest_and_reprocess(
        client, monkeypatch, tmp_path
    )

    with SessionLocal() as db:
        prior_job = db.get(IngestionJob, prior_job_id)
        new_job = db.get(IngestionJob, new_job_id)
        assert prior_job is not None and new_job is not None
        assert prior_job.status == "superseded"
        assert new_job.status == "completed"
        assert new_job.superseded_snapshot_storage_key is None

        expected_key = superseded_snapshot_storage_key(support.INGEST_WORKSPACE_ID, prior_job_id)
        assert prior_job.superseded_snapshot_storage_key == expected_key
        assert prior_job.superseded_snapshot_format == SUPERSEDED_SNAPSHOT_FORMAT
        assert prior_job.superseded_snapshot_sha256 is not None
        assert len(prior_job.superseded_snapshot_sha256) == 64
        assert prior_job.superseded_snapshot_row_count == sum(item[4] for item in original_summary)
        assert prior_job.superseded_snapshot_parser_version == "fermplot_csv_v3"

        snap_path = resolve_superseded_snapshot_path(expected_key)
        raw = snap_path.read_bytes()
        assert raw[4:8] == b"\x00\x00\x00\x00"  # deterministic gzip mtime=0
        assert prior_job.superseded_snapshot_bytes == len(raw)
        assert prior_job.superseded_snapshot_sha256 == sha256_hex(raw)

        # Live measurement_channels contains only the current generation.
        live_job_ids = set(
            db.scalars(
                select(MeasurementChannel.ingestion_job_id).where(
                    MeasurementChannel.data_source_id == source_id
                )
            ).all()
        )
        assert live_job_ids == {new_job_id}

        records = list(
            read_superseded_snapshot_records(
                expected_key,
                expected_sha256=prior_job.superseded_snapshot_sha256,
                expected_bytes=prior_job.superseded_snapshot_bytes,
            )
        )
        assert len(records) == len(original_summary)
        assert [
            (r["column_name"], r["time_hours"], r["value"], r["row_index"], r["point_count"])
            for r in records
        ] == original_summary


def test_rollback_after_snapshot_write_leaves_zero_orphan_files(
    client, requires_postgres, monkeypatch, tmp_path
):
    auth = support.prepare_ingest_env(monkeypatch, tmp_path)
    run_id = support.create_run("Rollback Cleanup Run")
    ingested = support.ingest(
        client,
        auth,
        "rollback.csv",
        "Time (h),Glucose (g/L)\n0,10.0\n1,12.0\n",
        run_id,
    )
    source_id = UUID(ingested["data_source_id"])
    prior_job_id = UUID(ingested["id"])
    expected_path = resolve_superseded_snapshot_path(
        superseded_snapshot_storage_key(support.INGEST_WORKSPACE_ID, prior_job_id)
    )

    # Outer transaction rollback after pipeline snapshot write.
    def boom_after_replace(*_args, **_kwargs):
        assert expected_path.is_file()
        raise RuntimeError("simulated DB failure after snapshot write")

    monkeypatch.setattr(IngestionPipeline, "_replay_curation_actions", boom_after_replace)
    with SessionLocal() as db:
        with pytest.raises(RuntimeError, match="simulated DB failure"):
            IngestionPipeline(db).reprocess(
                str(source_id),
                actor="tester",
                workspace_id=support.INGEST_WORKSPACE_ID,
            )
        db.rollback()

    assert not expected_path.exists()
    with SessionLocal() as db:
        prior = db.get(IngestionJob, prior_job_id)
        assert prior is not None and prior.status == "completed"
        assert prior.superseded_snapshot_storage_key is None
        assert (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.ingestion_job_id == prior_job_id)
            .count()
            > 0
        )

    # Savepoint rollback inside an outer transaction that commits.
    def _abort_in_savepoint(db, source):
        with db.begin_nested():
            capture_superseded_generation_snapshots(
                db, data_source=source, replacing_job_id=uuid4()
            )
            assert expected_path.is_file()
            raise RuntimeError("savepoint abort")

    with SessionLocal() as db:
        source = db.get(DataSource, source_id)
        assert source is not None
        with pytest.raises(RuntimeError, match="savepoint abort"):
            _abort_in_savepoint(db, source)
        db.commit()
    assert not expected_path.exists()


def test_workspace_export_and_per_job_download_endpoints(
    client, requires_postgres, monkeypatch, tmp_path
):
    headers, run_id, _source_id, prior_job_id, new_job_id, _summary = _ingest_and_reprocess(
        client, monkeypatch, tmp_path
    )
    with SessionLocal() as db:
        prior_job = db.get(IngestionJob, prior_job_id)
        assert prior_job is not None
        expected_key = prior_job.superseded_snapshot_storage_key
        expected_sha = prior_job.superseded_snapshot_sha256
        expected_bytes = prior_job.superseded_snapshot_bytes
        assert expected_key is not None and expected_sha is not None
    snap_path = resolve_superseded_snapshot_path(expected_key)
    snap_raw = snap_path.read_bytes()

    # 1. Default workspace export: lineage ledger + SHA-256, NO .jsonl.gz bundled.
    default_resp = client.get("/api/workspace-export", headers=headers)
    assert default_resp.status_code == 200, default_resp.text
    default_zip = tmp_path / "default.zip"
    default_zip.write_bytes(default_resp.content)
    assert verify_workspace_bundle(default_zip).ok is True
    with zipfile.ZipFile(default_zip, "r") as zf:
        names = set(zf.namelist())
        assert not any("/superseded/" in name for name in names)
        retained = json.loads(zf.read(f"runs/{run_id}/retained_results.json"))
        lineage = retained["reprocessing_lineage"]
        assert len(lineage) == 1
        assert lineage[0]["job_id"] == str(prior_job_id)
        assert lineage[0]["snapshot"]["sha256"] == expected_sha
        assert lineage[0]["snapshot"]["bytes"] == expected_bytes
        assert lineage[0]["snapshot"]["bundled_member"] is None

    # 2. Opt-in workspace export: verified .jsonl.gz bundled & accepted by verify_workspace_bundle.
    optin_resp = client.get(
        "/api/workspace-export",
        params={"include_superseded_snapshots": "true"},
        headers=headers,
    )
    assert optin_resp.status_code == 200, optin_resp.text
    optin_zip = tmp_path / "optin.zip"
    optin_zip.write_bytes(optin_resp.content)
    report = verify_workspace_bundle(optin_zip)
    assert report.ok is True, report.errors
    expected_member = f"runs/{run_id}/superseded/{prior_job_id}.jsonl.gz"
    with zipfile.ZipFile(optin_zip, "r") as zf:
        assert expected_member in set(zf.namelist())
        assert zf.read(expected_member) == snap_raw
        retained = json.loads(zf.read(f"runs/{run_id}/retained_results.json"))
        assert retained["reprocessing_lineage"][0]["snapshot"]["bundled_member"] == expected_member

    # 3. Per-job download: non-admin roles refused (403).
    for role in ("viewer", "technician", "scientist"):
        role_auth = support.ingest_session(role)
        denied = client.get(
            f"/api/runs/{run_id}/superseded-snapshots/{prior_job_id}",
            headers={
                "Authorization": role_auth,
                "X-Workspace-ID": str(support.INGEST_WORKSPACE_ID),
            },
        )
        assert denied.status_code == 403
        assert denied.json()["detail"] == {"code": "workspace_permission_denied"}

    # 4. Cross-workspace boundary returns 404; active non-superseded job returns 404.
    other_ws_id = uuid4()
    with SessionLocal() as db:
        db.add(Workspace(id=other_ws_id, slug=f"other-{other_ws_id.hex[:8]}", name="Other WS"))
        db.commit()
    other_admin = commit_user(f"other-admin-{uuid4().hex}@example.test", display_name="Other Admin")
    commit_membership(other_admin, other_ws_id, "admin")
    other_headers = {
        "Authorization": session_authorization(other_admin),
        "X-Workspace-ID": str(other_ws_id),
    }
    assert (
        client.get(
            f"/api/runs/{run_id}/superseded-snapshots/{prior_job_id}",
            headers=other_headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/runs/{run_id}/superseded-snapshots/{new_job_id}",
            headers=headers,
        ).status_code
        == 404
    )

    # 5. Admin download succeeds, preserves immutable file on disk, and records AuditAction.EXPORT.
    dl = client.get(
        f"/api/runs/{run_id}/superseded-snapshots/{prior_job_id}",
        headers=headers,
    )
    assert dl.status_code == 200, dl.text
    assert dl.headers["content-type"] == "application/gzip"
    assert "no-store" in dl.headers["cache-control"].lower()
    assert dl.content == snap_raw
    assert snap_path.is_file()
    lines = [json.loads(line) for line in gzip.decompress(dl.content).decode("utf-8").splitlines()]
    assert len(lines) >= 1

    with SessionLocal() as db:
        audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.workspace_id == support.INGEST_WORKSPACE_ID,
                AuditLog.action == AuditAction.EXPORT,
                AuditLog.target_type == TargetType.INGESTION_JOB,
                AuditLog.target_id == str(prior_job_id),
            )
            .all()
        )
        assert len(audits) == 1
        assert audits[0].after_json is not None
        assert audits[0].after_json["sha256"] == expected_sha

    # 6. Checksum mismatch refusal on both download endpoint and opt-in workspace export.
    corrupted = bytearray(snap_raw)
    corrupted[-1] ^= 0xFF
    snap_path.write_bytes(bytes(corrupted))

    bad_dl = client.get(
        f"/api/runs/{run_id}/superseded-snapshots/{prior_job_id}",
        headers=headers,
    )
    assert bad_dl.status_code == 503
    assert bad_dl.json()["detail"]["code"] == "superseded_snapshot_checksum_mismatch"

    bad_export = client.get(
        "/api/workspace-export",
        params={"include_superseded_snapshots": "true"},
        headers=headers,
    )
    assert bad_export.status_code == 503
    assert bad_export.json()["detail"]["code"] == "superseded_snapshot_checksum_mismatch"


def test_migration_0185_superseded_snapshots_upgrade_constraints_and_downgrade(guarded_database):
    previous = "audit_change_reason_20261228"
    current = "superseded_snapshots_20261228"
    target = prepared_target(guarded_database, "superseded_0185", previous)
    engine = create_engine(target.migration_database_url)
    expected_cols = {
        "superseded_snapshot_storage_key",
        "superseded_snapshot_sha256",
        "superseded_snapshot_bytes",
        "superseded_snapshot_row_count",
        "superseded_snapshot_format",
        "superseded_snapshot_parser_version",
        "superseded_snapshot_source_profile_revision",
    }
    expected_chks = {
        "chk_ingestion_jobs_superseded_snapshot_format",
        "chk_ingestion_jobs_superseded_snapshot_sha256",
        "chk_ingestion_jobs_superseded_snapshot_bytes",
        "chk_ingestion_jobs_superseded_snapshot_row_count",
        "chk_ingestion_jobs_superseded_snapshot_atomic",
    }

    def _cols(conn):
        return set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'ingestion_jobs' "
                    "AND column_name LIKE 'superseded_snapshot_%'"
                )
            ).scalars()
        )

    def _chks(conn):
        return set(
            conn.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conrelid = 'public.ingestion_jobs'::regclass "
                    "AND conname LIKE 'chk_ingestion_jobs_superseded_snapshot_%'"
                )
            ).scalars()
        )

    try:
        with engine.connect() as conn:
            assert _cols(conn) == set()
            assert _chks(conn) == set()

        up = _alembic(target, "upgrade", current)
        assert up.returncode == 0, up.stderr
        chk = _alembic(target, "check")
        assert chk.returncode == 0, chk.stdout + chk.stderr

        with engine.begin() as conn:
            assert _cols(conn) == expected_cols
            assert _chks(conn) == expected_chks
            ws_id = conn.scalar(text("SELECT id FROM workspaces ORDER BY id LIMIT 1"))
            run_id = conn.scalar(
                text("INSERT INTO runs (workspace_id, name) VALUES (:ws, 'Mig Run') RETURNING id"),
                {"ws": ws_id},
            )
            ds_id = conn.scalar(
                text(
                    "INSERT INTO data_sources (workspace_id, run_id, source_type) "
                    "VALUES (:ws, :run, 'csv') RETURNING id"
                ),
                {"ws": ws_id, "run": run_id},
            )
            # Valid full snapshot metadata passes.
            conn.execute(
                text(
                    "INSERT INTO ingestion_jobs (data_source_id, status, "
                    "superseded_snapshot_storage_key, superseded_snapshot_sha256, "
                    "superseded_snapshot_bytes, superseded_snapshot_row_count, "
                    "superseded_snapshot_format, superseded_snapshot_parser_version, "
                    "superseded_snapshot_source_profile_revision) "
                    "VALUES (:ds, 'superseded', 'superseded_generations/a/b.jsonl.gz', :sha, "
                    "128, 10, 'channel_jsonl_gz_v1', 'fermplot_csv_v3', 2)"
                ),
                {"ds": ds_id, "sha": "a" * 64},
            )

        bad_cases = [
            (
                "chk_ingestion_jobs_superseded_snapshot_format",
                "superseded_generations/a/b.jsonl.gz",
                "a" * 64,
                10,
                1,
                "bad_format",
            ),
            (
                "chk_ingestion_jobs_superseded_snapshot_sha256",
                "superseded_generations/a/b.jsonl.gz",
                "not-hex",
                10,
                1,
                "channel_jsonl_gz_v1",
            ),
            (
                "chk_ingestion_jobs_superseded_snapshot_bytes",
                "superseded_generations/a/b.jsonl.gz",
                "a" * 64,
                -1,
                1,
                "channel_jsonl_gz_v1",
            ),
            (
                "chk_ingestion_jobs_superseded_snapshot_row_count",
                "superseded_generations/a/b.jsonl.gz",
                "a" * 64,
                10,
                -1,
                "channel_jsonl_gz_v1",
            ),
            (
                "chk_ingestion_jobs_superseded_snapshot_atomic",
                "superseded_generations/a/b.jsonl.gz",
                None,
                None,
                None,
                None,
            ),
        ]
        for constraint_name, key, sha, nbytes, nrows, fmt in bad_cases:
            with pytest.raises(IntegrityError) as exc_info:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO ingestion_jobs (data_source_id, status, "
                            "superseded_snapshot_storage_key, superseded_snapshot_sha256, "
                            "superseded_snapshot_bytes, superseded_snapshot_row_count, "
                            "superseded_snapshot_format) "
                            "VALUES (:ds, 'superseded', :k, :s, :b, :r, :f)"
                        ),
                        {"ds": ds_id, "k": key, "s": sha, "b": nbytes, "r": nrows, "f": fmt},
                    )
            orig = exc_info.value.orig
            assert isinstance(orig, psycopg.errors.CheckViolation)
            assert orig.diag.constraint_name == constraint_name

        down = _alembic(target, "downgrade", previous)
        assert down.returncode == 0, down.stderr
        with engine.connect() as conn:
            assert _cols(conn) == set()
            assert _chks(conn) == set()
    finally:
        engine.dispose()
