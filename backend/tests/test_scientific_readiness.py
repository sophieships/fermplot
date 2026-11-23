"""Historical source-unit review, stale manifests and preservation of point overrides."""

import json
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db.database import SessionLocal
from app.db.scientific_readiness import write_inventory
from app.models.domain import AssayResult, AuditLog, CurationAction, DataSource, IngestionJob, UploadedFile, Sample, Measurement, MeasurementChannel, MeasurementPointOverride, MeasurementType, MetricMapping, Run, Unit
from app.services.audit_context import AuditContext
from app.services.acquisitions import source_cell_origin
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_readiness import ReadinessInventory, apply_readiness_batch, readiness_digest, readiness_counts
from tests.unit_resolution_support import create_run, glucose_plan, ingest, keyed, prepare_ingest_env, run_data_admission

API_KEY = "test-unit-resolution-key"

pytestmark = pytest.mark.integration


@pytest.fixture
def historical(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "uploads"))
    with SessionLocal() as db:
        metric = db.query(MeasurementType).filter_by(code="glucose").one()
        metric.is_reviewed = True
        db.commit()
    run_id = UUID(create_run("historical-readiness"))
    ingest(client, api_key, "historical.csv", "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n", str(run_id))
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.unit_evidence = None
        db.query(MetricMapping).update({"is_confirmed": True})
        _override(db, channel, 0, 9.25)
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id, glucose_plan(db)


def _override(db, channel, row_index, value) -> None:
    action = CurationAction(
        id=uuid4(), workspace_id=channel.workspace_id, action_type="edit_value",
        actor="curator", status="applied",
    )
    db.add(action)
    db.flush()
    db.add(MeasurementPointOverride(
        curation_action_id=action.id, workspace_id=channel.workspace_id,
        data_source_id=channel.data_source_id, column_name=channel.column_name,
        row_index=row_index, value=value,
    ))


def _unconverted(db, run_id) -> None:
    _channel(db, run_id).value = [1.0, 2000.0]
    db.commit()


def _channel(db, run_id) -> MeasurementChannel:
    return db.scalars(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)).one()


def _decisions(db, run_id) -> dict:
    review = _channel(db, run_id).unit_review or {"groups": []}
    return {group["decision"]: group["rows"] for group in review["groups"]}


def _batch(db, historical):
    _, workspace_id, plan = historical
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30)
    batches = list(inventory.batches())
    assert len(batches) == 1
    return batches[0]


def _apply(db, batch, plan, *, repair=False, deadline=None):
    return apply_readiness_batch(
        db, batch, plan, expected_digest=readiness_digest(batch.model_dump(mode="json")),
        ctx=AuditContext(actor_name="Readiness test", source="test"), reason="Reviewed synthetic evidence", enqueue_repair=repair,
        deadline=monotonic() + 10 if deadline is None else deadline,
    )


def test_inventory_reconciles_and_contains_without_rewriting_values(historical, tmp_path, client):
    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        before = db.get(Run, run_id).data_revision
        batch = _batch(db, historical)
        assert {row.row_index: (row.status, row.action) for row in batch.observations} == {
            0: ("safe", "admit"), 1: ("safe", "admit"),
        }
        assert {row.source_state for row in batch.observations} == {"verified"}
        output = tmp_path / "inventory"
        report = write_inventory(db, workspace_id, plan, output)
        assert report["counts"]["measurement.total"] == 2
        assert report["counts"]["measurement.safe"] == 2
        assert db.get(Run, run_id).data_revision == before
        payload = next(path for path in output.glob("*.json") if path.name != "inventory.json").read_text()
        assert "value" not in payload and "file_path" not in payload
        result = _apply(db, batch, plan)
        db.commit()
        assert result["changed_observations"] == 2
        assert result["repaired_observations"] == 0
        assert db.get(Run, run_id).data_revision == before + 1
        assert _channel(db, run_id).value == [1.0, 2.0]
        assert _decisions(db, run_id) == {"safe": [[0, 1]]}
    assert run_data_admission(client, API_KEY, str(run_id)) == ({"glucose": [9.25, 2.0]}, [])


@pytest.mark.parametrize("change", ["value", "revision", "mapping", "digest", "epoch"])
def test_apply_rejects_stale_evidence_atomically(historical, monkeypatch, change):
    run_id, _, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
        db.rollback()
        if change == "value":
            _channel(db, run_id).value = [12.0, 2.0]
        elif change == "revision":
            db.get(Run, run_id).data_revision += 1
        elif change == "mapping":
            db.query(MetricMapping).one().is_confirmed = False
        db.commit()
        if change == "digest":
            batch.observations[0].status = "unresolved"
        if change == "epoch":
            from app.services import scientific_readiness

            fence = scientific_readiness.fence_catalog_epoch

            def concurrent_catalogue_write(session, expected):
                with SessionLocal() as writer:
                    writer.execute(text("UPDATE unit_aliases SET alias=alias WHERE false"))
                    writer.commit()
                fence(session, expected)

            monkeypatch.setattr(scientific_readiness, "fence_catalog_epoch", concurrent_catalogue_write)
        before_apply = db.get(Run, run_id).data_revision
        with pytest.raises((ValueError, RuntimeError)):
            _apply(db, batch, plan, repair=change == "epoch")
        db.rollback()
        assert _channel(db, run_id).unit_review is None
        assert db.get(Run, run_id).data_revision == before_apply
        assert db.query(IngestionJob).filter_by(status="pending").count() == 0


@pytest.mark.parametrize("strict", ["true", "false"], ids=["strict", "non-strict"])
def test_apply_whose_audit_fails_commits_nothing(historical, rejecting_audit, monkeypatch, strict):
    run_id, _, plan = historical
    monkeypatch.setenv("AUDIT_STRICT", strict)
    with SessionLocal() as db:
        batch = _batch(db, historical)
        before_apply = db.get(Run, run_id).data_revision
        db.rollback()
        with pytest.raises(DBAPIError, match="forced audit failure"):
            _apply(db, batch, plan)
        db.rollback()
        assert _channel(db, run_id).unit_review is None
        assert db.get(Run, run_id).data_revision == before_apply
        assert db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.target_id == str(run_id))
        ) == 0


def test_an_apply_past_its_deadline_commits_nothing(historical):
    run_id, _, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
        before_apply = db.get(Run, run_id).data_revision
        db.rollback()
        with pytest.raises(TimeoutError, match="deadline"):
            _apply(db, batch, plan, deadline=monotonic())
        db.rollback()
        assert _channel(db, run_id).unit_review is None
        assert db.get(Run, run_id).data_revision == before_apply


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


@pytest.mark.parametrize("damage", ["missing", "checksum_mismatch"])
def test_unavailable_source_cannot_be_claimed_repairable(historical, damage):
    from app.services.upload_storage import resolve_upload_path

    run_id, _, plan = historical
    with SessionLocal() as db:
        source = db.query(DataSource).one()
        path = resolve_upload_path(db.get(UploadedFile, source.uploaded_file_id).file_path)
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(b"Changed retained bytes")
        _unconverted(db, run_id)
        batch = _batch(db, historical)
        assert {(row.status, row.source_state) for row in batch.observations} == {
            ("unresolved", damage),
        }
        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert result["queued_job_ids"] == []
        assert _decisions(db, run_id) == {"unresolved": [[0, 1]]}


def _assay(client, run_id, unit, **value) -> UUID:
    headers = {"X-Api-Key": API_KEY}
    sample = client.post(f"/api/runs/{run_id}/samples", headers=keyed(headers),
                         json={"sample_code": "Readiness assay", "sample_time_hours": 1})
    assert sample.status_code == 201, sample.text
    result = client.post(f"/api/samples/{sample.json()['result']['id']}/assay-results", headers=keyed(headers),
                         json={"measurement_type_code": "glucose", "unit_symbol": unit, **value})
    assert result.status_code == 201, result.text
    return UUID(result.json()["result"]["id"])


@pytest.mark.parametrize("text_result", [False, True])
def test_retained_assay_evidence_is_admitted_without_inventing_a_value(historical, client, text_result):
    from app.services.scientific_eligibility import assay_ineligibility_reason

    run_id, _, plan = historical
    value = {"value_text": "Below detection"} if text_result else {"value_numeric": 1000}
    assay_id = _assay(client, run_id, "mg/L", **value)
    with SessionLocal() as db:
        assay = db.get(AssayResult, assay_id)
        assay.result_metadata = {}
        db.commit()
        batch = _batch(db, historical)
        reviewed = next(row for row in batch.observations if row.kind == "assay")
        assert (reviewed.status, reviewed.action) == ("safe", "admit")
        _apply(db, batch, plan)
        db.commit()
        assay = db.get(AssayResult, assay.id)
        assert assay.canonical_value_numeric == (None if text_result else 1)
        reason = db.scalar(select(assay_ineligibility_reason(
            AssayResult, unit_fingerprints=unit_evidence_fingerprints(db)
        )).where(AssayResult.id == assay.id))
        assert reason is None


@pytest.mark.parametrize(
    ("unit", "canonical"), [("g/L", 1000.0), ("mg/L", 5.0)], ids=["unapproved-unit", "unexplained-value"]
)
def test_an_assay_whose_unit_or_canonical_value_is_unexplained_stays_withheld(
    historical, client, unit, canonical
):
    assay_id = _assay(client, historical[0], unit, value_numeric=1000)
    with SessionLocal() as db:
        assay = db.get(AssayResult, assay_id)
        assay.result_metadata, assay.canonical_value_numeric = {}, canonical
        db.commit()
        reviewed = next(row for row in _batch(db, historical).observations if row.kind == "assay")
    assert (reviewed.status, reviewed.action) == ("withheld", "contain")


@pytest.mark.parametrize("source_link", [True, False])
def test_inventory_counts_projection_aliases_apart_from_measurements(historical, source_link):
    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        sample = Sample(id=uuid4(), run_id=run_id, sample_code="Projection", sample_time_hours=0)
        db.add(sample)
        db.flush()
        projection = AssayResult(
            id=uuid4(), sample_id=sample.id, run_id=run_id,
            data_source_id=channel.data_source_id if source_link else None,
            acquisition_id=channel.acquisition_id,
            acquisition_source_segment_id=channel.acquisition_source_segment_id,
            observation_origin=source_cell_origin(channel.data_source_id, 0, channel.column_name),
            measurement_id=db.scalars(select(Measurement.id).where(Measurement.run_id == run_id).order_by(Measurement.time_hours)).first(),
            measurement_type_id=channel.measurement_type_id, value_numeric=9.25,
        )
        db.add(projection)
        db.flush()
        projection.measurement_id = None
        db.commit()
        batches = list(ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30).batches())
        assert readiness_counts(iter(batches)) == {
            "measurement.total": 2, "measurement.safe": 2,
            "assay_projection.total": 1, "assay_projection.withheld": 1,
        }
        (run_batch,) = batches
        projection_row = next(row for row in run_batch.observations if row.kind == "assay_projection")
        assert projection_row.action == "preserve"


def test_inventory_batches_reconcile_without_exceeding_the_batch_budget(historical, client):
    from app.services.scientific_readiness import BATCH_SIZE

    run_id, workspace_id, plan = historical
    count = 2500
    rows = "".join(f"{row},{1000 + row}\n" for row in range(count))
    detail = ingest(client, API_KEY, "long.csv", f"Time (h),Glucose (mg/L)\n{rows}", str(run_id))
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


def test_an_unconfirmed_mapping_is_repaired_by_reprocess_not_admitted_by_review(historical):
    run_id, _, _ = historical
    with SessionLocal() as db:
        _channel(db, run_id).unit_evidence = {"schema_version": 1, "mapping_confirmed": False}
        db.commit()
        row = next(row for row in _batch(db, historical).observations if row.row_index == 0)
        assert (row.status, row.action, row.reason) == (
            "repairable", "reprocess", "verified_source_reprocess_required",
        )


def test_an_unconfirmed_mapping_whose_values_are_unexplained_is_contained_not_repaired(historical):
    run_id = historical[0]
    with SessionLocal() as db:
        db.query(MetricMapping).update({"is_confirmed": False})
        _unconverted(db, run_id)
        assert {(row.status, row.action) for row in _batch(db, historical).observations} == {
            ("withheld", "contain"),
        }


def _reprocess_only(db, historical) -> None:
    batch = _batch(db, historical)
    assert {(row.status, row.action) for row in batch.observations} == {
        ("repairable", "reprocess"),
    }


@pytest.mark.parametrize("reported", [[0.0, 0.0], [0.0, 2000.0]])
def test_a_value_that_converts_under_any_factor_proves_no_conversion(historical, reported):
    run_id, workspace_id, _ = historical
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.source_value = reported
        channel.value = [value / 1000 for value in reported]
        milligrams = db.query(Unit).filter_by(symbol="mg/L").one()
        milligrams.conversion_factor_numerator, milligrams.conversion_factor_denominator = 1, 100
        db.commit()
        _reprocess_only(db, (run_id, workspace_id, glucose_plan(db)))


def test_a_converted_channel_without_reported_values_is_not_admitted(historical):
    run_id, _, _ = historical
    with SessionLocal() as db:
        _channel(db, run_id).source_value = None
        db.commit()
        _reprocess_only(db, historical)


def test_a_mapping_unit_that_no_longer_names_the_source_unit_blocks_admission(historical):
    with SessionLocal() as db:
        db.query(MetricMapping).one().unit_symbol_raw = "g/L"
        db.commit()
        _reprocess_only(db, historical)


def test_a_point_override_after_the_inventory_refuses_the_apply(historical):
    run_id, _, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
        db.rollback()
        _override(db, _channel(db, run_id), 1, 5.0)
        db.commit()
        with pytest.raises(ValueError, match="evidence changed"):
            _apply(db, batch, plan)
        db.rollback()
        assert _channel(db, run_id).unit_review is None


@pytest.mark.parametrize(
    ("change", "refusal"),
    [
        (lambda manifest: {"schema_version": 1}, "Input should be 2"),
        (
            lambda manifest: {"observations": manifest["observations"] * 2},
            "Observation identities must be unique",
        ),
    ],
    ids=["version-1", "repeated-observation"],
)
def test_a_malformed_manifest_is_refused(historical, monkeypatch, tmp_path, change, refusal):
    from pydantic import ValidationError

    from app.db.database import engine
    from app.db.scientific_readiness import main

    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical).model_dump(mode="json")
    manifest = batch | change(batch)
    (tmp_path / "plan.json").write_text(plan.model_dump_json())
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setenv("MIGRATION_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr("sys.argv", [
        "scientific_readiness", "--workspace", str(workspace_id),
        "--plan", str(tmp_path / "plan.json"), "--apply", str(tmp_path / "manifest.json"),
        "--expected-digest", readiness_digest(manifest), "--actor", "Readiness test",
        "--reason", "Reviewed synthetic evidence",
    ])
    with pytest.raises(ValidationError, match=refusal):
        main()
    with SessionLocal() as db:
        assert _channel(db, run_id).unit_review is None


def test_an_assay_file_result_under_another_metric_version_is_repaired_not_admitted(
    historical, client
):
    run_id, _, _ = historical
    ingest(
        client,
        API_KEY,
        "readiness-assay.csv",
        "sample_code,sample_time_hours,analyte,value,unit\nS-1,1,glucose,1000,mg/L\n",
        str(run_id),
        file_kind="assay",
    )
    with SessionLocal() as db:
        db.query(AssayResult).one().measurement_type_version += 1
        db.commit()
        assay = next(row for row in _batch(db, historical).observations if row.kind == "assay")
        assert (assay.status, assay.action, assay.reason, assay.source_state) == (
            "repairable",
            "reprocess",
            "verified_source_reprocess_required",
            "verified",
        )
