"""Historical source-unit review, stale manifests and preservation of point overrides."""

import json
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.database import SessionLocal
from app.db.scientific_readiness import write_inventory
from app.models.domain import (
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UploadedFile,
)
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.channel_fetch import fetch_stored_channels
from app.services.retained_unit_proof import reported_values_explain_channel
from app.services.scientific_readiness import ReadinessInventory, readiness_digest
from app.services.unit_resolution import load_unit_resolver
from tests.response_fixtures import _plan
from tests.scientific_readiness_fixtures import _apply, _batch, _channel, _override
from tests.scientific_readiness_fixtures import historical as historical
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    glucose_plan,
    ingest,
    mapping_for,
    run_data_admission,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env
from tests.unit_resolution_support import ingest_auth as ingest_auth

pytestmark = pytest.mark.integration


def _unconverted(db, run_id) -> None:
    _channel(db, run_id).value = [1.0, 2000.0]
    db.commit()


def _decisions(db, run_id) -> dict:
    review = _channel(db, run_id).unit_review or {"groups": []}
    return {group["decision"]: group["rows"] for group in review["groups"]}


def test_inventory_reconciles_and_contains_without_rewriting_values(
    ingest_auth, historical, tmp_path, client
):
    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        before = db.get_one(Run, run_id).data_revision
        batch = _batch(db, historical)
        assert {row.row_index: (row.status, row.action) for row in batch.observations} == {
            0: ("safe", "admit"),
            1: ("safe", "admit"),
        }
        assert {row.source_state for row in batch.observations} == {"verified"}
        output = tmp_path / "inventory"
        report = write_inventory(db, workspace_id, plan, output)
        assert report["counts"]["measurement.total"] == 2
        assert report["counts"]["measurement.safe"] == 2
        assert db.get_one(Run, run_id).data_revision == before
        payload = next(
            path for path in output.glob("*.json") if path.name != "inventory.json"
        ).read_text()
        assert "value" not in payload and "file_path" not in payload
        result = _apply(db, batch, plan)
        db.commit()
        assert result["changed_observations"] == 2
        assert result["repaired_observations"] == 0
        assert db.get_one(Run, run_id).data_revision == before + 1
        assert _channel(db, run_id).value == [1.0, 2.0]
        assert _decisions(db, run_id) == {"safe": [[0, 1]]}
    assert run_data_admission(client, ingest_auth, str(run_id)) == ({"glucose": [9.25, 2.0]}, [])


def test_apply_rejects_stale_evidence_atomically(historical, monkeypatch):
    from app.services import scientific_readiness

    run_id, _, plan = historical

    def value(db, undo):
        _channel(db, run_id).value = [1.0 if undo else 12.0, 2.0]

    def revision(db, undo):
        db.get_one(Run, run_id).data_revision += -1 if undo else 1

    def mapping(db, undo):
        db.query(MetricMapping).one().is_confirmed = undo

    def nothing_written(db):
        db.rollback()
        assert _channel(db, run_id).unit_review is None
        assert db.query(IngestionJob).filter_by(status="pending").count() == 0
        return db.get_one(Run, run_id).data_revision

    with SessionLocal() as db:
        batch = _batch(db, historical)
        before = db.get_one(Run, run_id).data_revision
        for change in (value, revision, mapping):
            change(db, False)
            db.commit()
            with pytest.raises((ValueError, RuntimeError)):
                _apply(db, batch, plan)
            assert nothing_written(db) == before + (change is revision)
            change(db, True)
            db.commit()

        with pytest.raises(TimeoutError, match="deadline"):
            _apply(db, batch, plan, deadline=monotonic())
        assert nothing_written(db) == before

        altered = batch.model_copy(deep=True)
        altered.observations[0].status = "unresolved"
        with pytest.raises((ValueError, RuntimeError)):
            _apply(db, altered, plan)
        assert nothing_written(db) == before

        fence = scientific_readiness.fence_catalog_epoch

        def concurrent_catalogue_write(session, expected):
            with SessionLocal() as writer:
                writer.execute(text("UPDATE unit_aliases SET alias=alias WHERE false"))
                writer.commit()
            fence(session, expected)

        with monkeypatch.context() as patched:
            patched.setattr(scientific_readiness, "fence_catalog_epoch", concurrent_catalogue_write)
            with pytest.raises((ValueError, RuntimeError)):
                _apply(db, batch, plan, repair=True)
        assert nothing_written(db) == before

        batch = _batch(db, historical)
        _override(db, _channel(db, run_id), 1, 5.0)
        db.commit()
        with pytest.raises(ValueError, match="evidence changed"):
            _apply(db, batch, plan)
        assert nothing_written(db) == before


def test_apply_whose_audit_fails_commits_nothing(historical, rejecting_audit, monkeypatch):
    run_id, _, plan = historical
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", "false")
    with SessionLocal() as db:
        batch = _batch(db, historical)
        before_apply = db.get_one(Run, run_id).data_revision
        db.rollback()
        with pytest.raises(DBAPIError, match="forced audit failure"):
            _apply(db, batch, plan)
        db.rollback()
        assert _channel(db, run_id).unit_review is None
        assert db.get_one(Run, run_id).data_revision == before_apply
        assert (
            db.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.target_id == str(run_id))
            )
            == 0
        )


def test_queued_repair_is_contained_until_a_new_generation_succeeds(historical):
    from app.workers.ingestion import IngestionWorker

    run_id, _, plan = historical
    with SessionLocal() as db:
        _unconverted(db, run_id)
        batch = _batch(db, historical)
        assert {row.action for row in batch.observations} == {"reprocess"}
        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert len(result["queued_job_ids"]) == 1
        assert result["repaired_observations"] == 0
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with SessionLocal() as db:
        current = _batch(db, historical)
        assert {row.status for row in current.observations} == {"safe"}
        assert db.query(MetricMapping).one().is_confirmed is True


def test_unavailable_source_cannot_be_claimed_repairable(historical):
    from app.services.upload_storage import resolve_upload_path

    run_id, _, plan = historical
    with SessionLocal() as db:
        source = db.query(DataSource).one()
        path = resolve_upload_path(db.get_one(UploadedFile, source.uploaded_file_id).file_path)
        _unconverted(db, run_id)
        path.write_bytes(b"Changed retained bytes")
        changed = _batch(db, historical)
        path.unlink()
        batch = _batch(db, historical)
        for found, damage in ((changed, "checksum_mismatch"), (batch, "missing")):
            assert {(row.status, row.source_state) for row in found.observations} == {
                ("unresolved", damage),
            }
        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert result["queued_job_ids"] == []
        assert _decisions(db, run_id) == {"unresolved": [[0, 1]]}


def test_inventory_batches_reconcile_without_exceeding_the_batch_budget(
    ingest_auth, historical, client
):
    from app.services.scientific_readiness import BATCH_SIZE

    run_id, workspace_id, plan = historical
    count = 2500
    rows = "".join(f"{row},{1000 + row}\n" for row in range(count))
    detail = ingest(
        client, ingest_auth, "long.csv", f"Time (h),Glucose (mg/L)\n{rows}", str(run_id)
    )
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        batches = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30).batches()
        seen = set()
        for batch in batches:
            assert 0 < len(batch.observations) <= BATCH_SIZE
            for row in batch.observations:
                assert row.identity not in seen
                seen.add(row.identity)
        assert len(seen) == count + 2


def test_a_channel_stored_under_another_metric_version_is_repaired_not_admitted(historical):
    run_id, _, plan = historical
    with SessionLocal() as db:
        _channel(db, run_id).measurement_type_version += 1
        db.commit()
        batch = _batch(db, historical)
        assert {(row.status, row.action) for row in batch.observations} == {
            ("repairable", "reprocess"),
        }
        _apply(db, batch, plan)
        db.commit()
        assert _channel(db, run_id).value == [1.0, 2.0]
        assert _decisions(db, run_id) == {"withheld": [[0, 1]]}


def test_unchecked_airflow_can_be_queued_for_reprocess_but_cannot_be_admitted(
    gas_flow_ingest_env, client, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    run_id = UUID(create_run("historical airflow readiness"))
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        "Time (h),Air Flow [NL/min 0°C 1 atm]\n0,1.0\n",
        str(run_id),
    )
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        metric = db.get_one(MeasurementType, channel.measurement_type_id)
        metric.is_reviewed = True
        mapping = db.get_one(MetricMapping, channel.metric_mapping_id)
        mapping.is_confirmed = True
        channel.unit_evidence = None
        db.commit()
        plan = _plan(
            db,
            {"metric_id": metric.id, "unit_id": metric.default_unit_id},
            source_unit_ids=[channel.source_unit_id],
        )
        batch = _batch(db, (run_id, INGEST_WORKSPACE_ID, plan))
        [row] = batch.observations
        assert (row.status, row.action, row.reason) == (
            "repairable",
            "reprocess",
            "verified_source_reprocess_required",
        )

        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert len(result["queued_job_ids"]) == 1
        assert _decisions(db, run_id) == {"withheld": [[0, 0]]}
    assert run_data_admission(client, gas_flow_ingest_env, str(run_id)) == (
        {},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


def test_evidence_that_proves_no_conversion_is_reprocessed_or_contained_never_admitted(historical):
    run_id, workspace_id, _ = historical

    def reported(values):
        def change(db):
            channel = _channel(db, run_id)
            channel.source_value = values
            channel.value = [value / 1000 for value in values]
            milligrams = db.query(Unit).filter_by(symbol="mg/L").one()
            milligrams.conversion_factor_numerator = 1
            milligrams.conversion_factor_denominator = 100

        return change

    def no_reported_values(db):
        _channel(db, run_id).source_value = None

    def mapping_unit(origin):
        def change(db):
            mapping = db.query(MetricMapping).one()
            mapping.unit_symbol_raw, mapping.unit_origin = "g/L", origin

        return change

    def unconfirmed(db):
        _channel(db, run_id).unit_evidence = {"schema_version": 1, "mapping_confirmed": False}

    def unconfirmed_and_unexplained(db):
        db.query(MetricMapping).update({"is_confirmed": False})
        _channel(db, run_id).value = [1.0, 2000.0]

    reprocess = {("repairable", "reprocess", "verified_source_reprocess_required")}
    with SessionLocal() as db:
        for change in (
            reported([0.0, 0.0]),
            reported([0.0, 2000.0]),
            no_reported_values,
            mapping_unit("header"),
            mapping_unit("mapping"),
            unconfirmed,
        ):
            change(db)
            db.flush()
            batch = _batch(db, (run_id, workspace_id, glucose_plan(db)))
            assert {(row.status, row.action, row.reason) for row in batch.observations} == reprocess
            db.rollback()

        unconfirmed_and_unexplained(db)
        db.flush()
        assert {(row.status, row.action) for row in _batch(db, historical).observations} == {
            ("withheld", "contain"),
        }


def test_pilot_proof_refuses_a_unit_selected_after_the_catalog_was_loaded(
    gas_flow_ingest_env, client
):
    run_id = create_run("pilot flow with a stale catalog")
    header = "Air Flow [SL/h 20°C 1 atm]"
    ingest(client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header}\n0,1.0\n1,3.0\n", run_id)
    with SessionLocal() as db:
        units = {unit.id: unit for unit in db.scalars(select(Unit))}
        resolver = load_unit_resolver(db)
        # Mapping PATCH refuses a unit outside the gas references, so record the late choice
        # directly: the proof must still decline a unit its loaded catalog cannot bind.
        with SessionLocal() as writer:
            unit = Unit(symbol="new-flow-unit", name="New flow unit", unit_type="flow")
            writer.add(unit)
            writer.flush()
            stored = writer.get_one(MetricMapping, mapping_for(run_id, header).id)
            stored.unit_id = unit.id
            stored.unit_origin = "mapping"
            stored.is_confirmed = True
            writer.commit()

        mapping = mapping_for(run_id, header)
        metric = db.get_one(MeasurementType, mapping.measurement_type_id)
        chunks = fetch_stored_channels(
            db, INGEST_WORKSPACE_ID, run_ids=[run_id], metric_codes=["airflow_lpm"]
        )
        assert len(chunks) == 1
        canonical_unit_id, source_unit_id = metric.default_unit_id, chunks[0].channel.source_unit_id
        assert canonical_unit_id is not None and source_unit_id is not None
        approval = PilotMetricApproval(
            metric_id=metric.id,
            canonical_unit_id=canonical_unit_id,
            absent_unit="withhold",
            source_unit_ids=[source_unit_id],
            rationale="Synthetic proof for a stale catalog",
        )

        assert not reported_values_explain_channel(
            chunks, mapping, approval, units=units, resolver=resolver, metric=metric
        )


def test_a_malformed_manifest_is_refused(historical, monkeypatch, tmp_path):
    from pydantic import ValidationError

    from app.db.database import engine
    from app.db.scientific_readiness import main

    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical).model_dump(mode="json")
    (tmp_path / "plan.json").write_text(plan.model_dump_json())
    monkeypatch.setenv("MIGRATION_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    for change, refusal in (
        ({"schema_version": 1}, "Input should be 2"),
        ({"observations": batch["observations"] * 2}, "Observation identities must be unique"),
    ):
        manifest = batch | change
        (tmp_path / "manifest.json").write_text(json.dumps(manifest))
        monkeypatch.setattr(
            "sys.argv",
            [
                "scientific_readiness",
                "--workspace",
                str(workspace_id),
                "--plan",
                str(tmp_path / "plan.json"),
                "--apply",
                str(tmp_path / "manifest.json"),
                "--expected-digest",
                readiness_digest(manifest),
                "--actor",
                "Readiness test",
                "--reason",
                "Reviewed synthetic evidence",
            ],
        )
        with pytest.raises(ValidationError, match=refusal):
            main()
    with SessionLocal() as db:
        assert _channel(db, run_id).unit_review is None
