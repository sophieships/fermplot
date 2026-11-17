"""Historical source-unit review, stale manifests and preservation of point overrides."""

import json
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.db.scientific_readiness import write_inventory
from app.models.domain import AssayResult, CurationAction, DataSource, IngestionJob, UploadedFile, Sample, Measurement, MeasurementChannel, MeasurementPointOverride, MeasurementType, MetricMapping, Run, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.acquisitions import source_cell_origin
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_readiness import ReadinessInventory, apply_readiness_batch, readiness_digest, readiness_counts
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env, run_data_admission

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
        channel.value = [1.0, 2000.0]
        db.query(MetricMapping).update({"is_confirmed": True})
        action = CurationAction(
            id=uuid4(), workspace_id=channel.workspace_id, action_type="edit_value",
            actor="curator", status="applied",
        )
        db.add(action)
        db.flush()
        db.add(MeasurementPointOverride(
            curation_action_id=action.id, workspace_id=channel.workspace_id,
            data_source_id=channel.data_source_id, column_name=channel.column_name,
            row_index=0, value=9.25,
        ))
        db.commit()
        run = db.get(Run, run_id)
        metrics = db.scalars(select(MeasurementType)).all()
        units = db.scalars(select(Unit)).all()
        aliases = db.scalars(select(UnitAlias)).all()
        metric = next(row for row in metrics if row.code == "glucose")
        source = next(row for row in units if row.symbol == "mg/L")
        plan = PilotCataloguePlan.model_validate_json(json.dumps({
            "schema_version": 2,
            "expected_catalogue_digest": catalogue_snapshot(metrics, units, aliases)["catalogue_digest"],
            "reviewer": "Synthetic test fixture", "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "metrics": [{"metric_id": str(metric.id), "canonical_unit_id": str(metric.default_unit_id),
                         "absent_unit": "withhold", "source_unit_ids": [str(source.id)],
                         "rationale": "Synthetic conversion oracle", "conversions": []}],
        }))
        return run_id, run.workspace_id, plan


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


def _apply(db, batch, plan, *, repair=False):
    return apply_readiness_batch(
        db, batch, plan, expected_digest=readiness_digest(batch.model_dump(mode="json")),
        ctx=AuditContext(actor_name="Readiness test", source="test"), reason="Reviewed synthetic evidence", enqueue_repair=repair,
        deadline=monotonic() + 10,
    )


def test_inventory_reconciles_and_contains_without_rewriting_values(historical, tmp_path, client):
    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        before = db.get(Run, run_id).data_revision
        batch = _batch(db, historical)
        assert {row.row_index: (row.status, row.action) for row in batch.observations} == {
            0: ("safe", "admit"), 1: ("repairable", "reprocess"),
        }
        assert {row.source_state for row in batch.observations} == {"verified"}
        output = tmp_path / "inventory"
        report = write_inventory(db, workspace_id, plan, output)
        assert report["counts"]["measurement.total"] == 2
        assert report["counts"]["measurement.safe"] == 1
        assert report["counts"]["measurement.repairable"] == 1
        assert db.get(Run, run_id).data_revision == before
        payload = next(path for path in output.glob("*.json") if path.name != "inventory.json").read_text()
        assert "value" not in payload and "file_path" not in payload
        result = _apply(db, batch, plan)
        db.commit()
        assert result["changed_observations"] == 2
        assert result["repaired_observations"] == 0
        assert db.get(Run, run_id).data_revision == before + 1
        assert _channel(db, run_id).value == [1.0, 2000.0]
        assert _decisions(db, run_id) == {"safe": [[0, 0]], "withheld": [[1, 1]]}
    assert run_data_admission(client, API_KEY, str(run_id)) == (
        {"glucose": [9.25]}, [("glucose", "observation_withheld", 1)],
    )


@pytest.mark.parametrize("change", ["value", "revision", "mapping", "digest", "audit", "epoch"])
def test_apply_rejects_stale_or_unaudited_evidence_atomically(historical, monkeypatch, change):
    run_id, _, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
        db.rollback()
        if change == "value":
            _channel(db, run_id).value = [12.0, 2000.0]
        elif change == "revision":
            db.get(Run, run_id).data_revision += 1
        elif change == "mapping":
            db.query(MetricMapping).one().is_confirmed = False
        db.commit()
        if change == "digest":
            batch.observations[0].status = "unresolved"
        if change == "audit":
            monkeypatch.setattr("app.services.scientific_readiness.log_event", lambda *a, **kw: False)
        elif change == "epoch":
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


def test_queued_repair_is_contained_until_a_new_generation_succeeds(historical):
    from app.workers.ingestion import IngestionWorker

    run_id, _, plan = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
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
        batch = _batch(db, historical)
        rows = {row.row_index: row for row in batch.observations}
        assert rows[0].status == "safe"
        assert rows[1].status == "unresolved"
        assert rows[1].source_state == damage
        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert result["queued_job_ids"] == []
        assert _decisions(db, run_id) == {"safe": [[0, 0]], "unresolved": [[1, 1]]}


@pytest.mark.parametrize("text_result", [False, True])
def test_retained_assay_evidence_is_admitted_without_inventing_a_value(historical, client, text_result):
    from app.services.scientific_eligibility import assay_ineligibility_reason

    run_id, _, plan = historical
    headers = {"X-Api-Key": API_KEY}
    sample = client.post(f"/api/runs/{run_id}/samples", headers=keyed(headers),
                         json={"sample_code": "Readiness assay", "sample_time_hours": 1})
    assert sample.status_code == 201, sample.text
    value = {"value_text": "Below detection"} if text_result else {"value_numeric": 1000}
    result = client.post(f"/api/samples/{sample.json()['result']['id']}/assay-results", headers=keyed(headers),
                         json={"measurement_type_code": "glucose", "unit_symbol": "mg/L", **value})
    assert result.status_code == 201, result.text
    with SessionLocal() as db:
        assay = db.get(AssayResult, UUID(result.json()["result"]["id"]))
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
            "measurement.total": 2, "measurement.safe": 1, "measurement.repairable": 1,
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
        assert _channel(db, run_id).value == [1.0, 2000.0]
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


SUPERSEDED_GLOBAL_DIGEST = "77ee26e3" + "0" * 56


def _glucose_plan(db):
    metrics = db.scalars(select(MeasurementType)).all()
    units = db.scalars(select(Unit)).all()
    metric = next(row for row in metrics if row.code == "glucose")
    source = next(row for row in units if row.symbol == "mg/L")
    return PilotCataloguePlan.model_validate_json(json.dumps({
        "schema_version": 2,
        "expected_catalogue_digest": catalogue_snapshot(
            metrics, units, db.scalars(select(UnitAlias)).all(),
        )["catalogue_digest"],
        "reviewer": "Synthetic test fixture", "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "metrics": [{"metric_id": str(metric.id), "canonical_unit_id": str(metric.default_unit_id),
                     "absent_unit": "withhold", "source_unit_ids": [str(source.id)],
                     "rationale": "Synthetic conversion oracle", "conversions": []}],
    }))


@pytest.fixture
def superseded(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    run_id = UUID(create_run("superseded-evidence"))
    ingest(client, api_key, "superseded.csv", "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n", str(run_id))
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.unit_evidence = {
            **channel.unit_evidence, "catalogue_fingerprint": SUPERSEDED_GLOBAL_DIGEST,
        }
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id


def _fingerprint(db, run_id):
    return _channel(db, run_id).unit_evidence["catalogue_fingerprint"]


def _restamp(workspace_id, plan, *, apply):
    from app.db.database import engine
    from app.db.scientific_readiness import restamp_workspace

    return restamp_workspace(
        engine, workspace_id, plan,
        ctx=AuditContext(actor_name="Restamp test", source="test") if apply else None,
        reason="Superseded global digest" if apply else None,
    )


def test_superseded_evidence_that_still_holds_is_restamped_after_a_dry_run(superseded, client):
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    run_id, workspace_id = superseded
    with SessionLocal() as db:
        plan = _glucose_plan(db)
        before = db.get(Run, run_id).data_revision
    dry = _restamp(workspace_id, plan, apply=False)
    assert (dry["examined"], dry["restamped"], dry["still_stale"]) == (2, 2, {})
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before
        assert workspace_has_stale_catalogue(db, workspace_id) is True
    applied = _restamp(workspace_id, plan, apply=True)
    assert (applied["examined"], applied["restamped"], applied["still_stale"]) == (2, 2, {})
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before + 1
        assert workspace_has_stale_catalogue(db, workspace_id) is False
        channel = _channel(db, run_id)
        assert _fingerprint(db, run_id) == unit_evidence_fingerprints(db)[
            str(channel.measurement_type_id)
        ]
        assert channel.value == [1.0, 2.0]
    assert run_data_admission(client, API_KEY, str(run_id)) == ({"glucose": [1.0, 2.0]}, [])
    assert _restamp(workspace_id, plan, apply=True)["examined"] == 0


def test_catalogue_status_reports_only_the_selected_workspace(superseded, client):
    from app.models.domain import Role, Workspace, WorkspaceMembership

    _, workspace_id = superseded
    other_id = uuid4()
    with SessionLocal() as db:
        member = db.scalars(select(WorkspaceMembership.service_principal_id).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.service_principal_id.is_not(None),
        )).one()
        db.add(Workspace(id=other_id, slug="catalogue-status-other", name="Other lab"))
        db.flush()
        db.add(WorkspaceMembership(
            id=uuid4(), workspace_id=other_id, service_principal_id=member,
            role_id=db.scalar(select(Role.id).where(Role.name == "viewer")),
        ))
        db.commit()
    key = {"X-Api-Key": API_KEY}

    def status(selected):
        return client.get("/api/catalogue-status", headers={**key, "X-Workspace-ID": str(selected)})

    assert status(workspace_id).json() == {"stale": True}
    assert status(other_id).json() == {"stale": False}
    with SessionLocal() as db:
        plan = _glucose_plan(db)
    _restamp(workspace_id, plan, apply=True)
    assert status(workspace_id).json() == {"stale": False}
    hidden = status(uuid4())
    assert (hidden.status_code, hidden.json()["detail"]) == (404, {"code": "workspace_not_found"})


def test_superseded_evidence_stays_stale_when_its_unit_chain_changed(superseded):
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    run_id, workspace_id = superseded
    with SessionLocal() as db:
        milligrams = db.query(Unit).filter_by(symbol="mg/L").one()
        milligrams.conversion_factor_numerator, milligrams.conversion_factor_denominator = 1, 100
        db.commit()
        plan = _glucose_plan(db)
        before = db.get(Run, run_id).data_revision
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["examined"], report["restamped"]) == (2, 0)
    assert report["still_stale"] == {"unit_evidence_changed": 2}
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before
        assert workspace_has_stale_catalogue(db, workspace_id) is True
        assert _fingerprint(db, run_id) == SUPERSEDED_GLOBAL_DIGEST


def test_a_channel_with_a_point_that_no_longer_converts_stays_stale(superseded):
    run_id, workspace_id = superseded
    with SessionLocal() as db:
        _channel(db, run_id).source_value = [1000.0, 3000.0]
        db.commit()
        plan = _glucose_plan(db)
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (0, {"unit_evidence_changed": 2})
    with SessionLocal() as db:
        assert _fingerprint(db, run_id) == SUPERSEDED_GLOBAL_DIGEST


def test_stale_total_leaves_out_archived_workspaces(superseded):
    from app.models.domain import Workspace
    from app.services.scientific_catalog import stale_observation_count

    _, workspace_id = superseded
    with SessionLocal() as db:
        assert stale_observation_count(db) == 2
        db.get(Workspace, workspace_id).status = "archived"
        db.commit()
        assert stale_observation_count(db) == 0


def test_unitless_rows_are_restamped_when_their_canonical_target_changes(superseded, client):
    from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    _, workspace_id = superseded
    run_id = UUID(create_run("unitless-target-change"))
    ingest(client, API_KEY, "unitless.csv",
           "Time (h),OD 600,pH\n0,0.4,7.0\n1,0.8,6.9\n", str(run_id))
    with SessionLocal() as db:
        for code in ("od_600", "ph"):
            db.query(MeasurementType).filter_by(code=code).one().is_reviewed = True
        db.commit()
        canonical = {"od_600": "AU", "ph": "pH"}
        adopt_canonical_units(db, CanonicalUnitPlan(workspace_scope="all", units=canonical),
                              actor="Restamp test", apply=True)
        db.commit()
        payload = _glucose_plan(db).model_dump(mode="json")
        for code, symbol in canonical.items():
            unit = db.query(Unit).filter_by(symbol=symbol).one()
            payload["metrics"].append({
                "metric_id": str(db.query(MeasurementType).filter_by(code=code).one().id),
                "canonical_unit_id": str(unit.id), "absent_unit": "withhold",
                "source_unit_ids": [str(unit.id)], "rationale": f"Synthetic unit {symbol}",
                "conversions": [],
            })
        plan = PilotCataloguePlan.model_validate_json(json.dumps(payload))
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (6, {})
    with SessionLocal() as db:
        assert workspace_has_stale_catalogue(db, workspace_id) is False
    assert sorted(run_data_admission(client, API_KEY, str(run_id))[1]) == [
        ("od_600", "reported_unit_missing", 2), ("ph", "reported_unit_missing", 2),
    ]
