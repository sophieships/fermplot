"""Historical source-unit review, stale manifests and preservation of curated corrections."""

import json
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, insert, text

from app.db.database import SessionLocal
from app.db.scientific_readiness import write_inventory
from app.models.domain import AssayResult, DataSource, IngestionJob, UploadedFile, Sample, Measurement, MeasurementChannel, MeasurementNormalized, MeasurementType, MetricMapping, Run, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import EVIDENCE_KEY, REVIEW_KEY, measurement_ineligibility_reason
from app.services.scientific_readiness import ReadinessInventory, apply_readiness_batch, readiness_digest, readiness_counts
from tests.channel_eligibility_fixtures import point_reasons, rewrite_run_channels
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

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
        observations = db.scalars(select(Measurement).where(Measurement.run_id == run_id).order_by(Measurement.time_hours)).all()
        for observation in observations:
            normalized = db.get(MeasurementNormalized, observation.normalized_measurement_id)
            metadata = dict(normalized.norm_metadata or {})
            metadata.pop(EVIDENCE_KEY)
            normalized.norm_metadata = metadata
            mapping = db.get(MetricMapping, normalized.metric_mapping_id)
            mapping.is_confirmed = True
        observations[0].value_numeric = 9.25
        db.get(MeasurementNormalized, observations[1].normalized_measurement_id).value_numeric = 2000
        observations[1].value_numeric = 2000
        rewrite_run_channels(db, run_id)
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
        return run_id, run.workspace_id, plan, [row.id for row in observations]


def _batch(db, historical):
    _, workspace_id, plan, _ = historical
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


def test_inventory_reconciles_and_contains_without_rewriting_values(historical, tmp_path):
    run_id, workspace_id, plan, ids = historical
    with SessionLocal() as db:
        before = db.get(Run, run_id).data_revision
        batch = _batch(db, historical)
        assert {row.status for row in batch.observations} == {"safe", "repairable"}
        assert {row.source_state for row in batch.observations} == {"verified"}
        output = tmp_path / "inventory"
        report = write_inventory(db, workspace_id, plan, output)
        assert report["counts"]["measurement.total"] == 2
        assert report["counts"]["measurement.safe"] == 1
        assert report["counts"]["measurement.repairable"] == 1
        assert db.get(Run, run_id).data_revision == before
        payload = next(path for path in output.glob("*.json") if path.name != "inventory.json").read_text()
        assert "value_numeric" not in payload and "file_path" not in payload
        result = _apply(db, batch, plan)
        db.commit()
        assert result["changed_observations"] == 2
        assert result["repaired_observations"] == 0
        assert db.get(Run, run_id).data_revision == before + 1
        assert db.get(Measurement, ids[0]).value_numeric == 9.25
        assert db.get(Measurement, ids[1]).value_numeric == 2000
        assert db.get(Measurement, ids[0]).measurement_metadata[REVIEW_KEY]["decision"] == "safe"
        reason = measurement_ineligibility_reason(
            Measurement, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db),
        )
        reasons = dict(db.execute(select(Measurement.id, reason).join(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        ).where(Measurement.run_id == run_id)).all())
        assert reasons == {ids[0]: None, ids[1]: "observation_withheld"}


@pytest.mark.parametrize("change", ["value", "revision", "mapping", "digest", "audit", "epoch"])
def test_apply_rejects_stale_or_unaudited_evidence_atomically(historical, monkeypatch, change):
    run_id, _, plan, ids = historical
    with SessionLocal() as db:
        batch = _batch(db, historical)
        db.rollback()
        if change == "value":
            db.get(Measurement, ids[0]).value_numeric = 12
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
        assert REVIEW_KEY not in (db.get(Measurement, ids[0]).measurement_metadata or {})
        assert db.get(Run, run_id).data_revision == before_apply
        assert db.query(IngestionJob).filter_by(status="pending").count() == 0


def test_queued_repair_is_contained_until_a_new_generation_succeeds(historical):
    from app.workers.ingestion import IngestionWorker

    run_id, _, plan, _ = historical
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

    _, _, plan, ids = historical
    with SessionLocal() as db:
        source = db.query(DataSource).one()
        path = resolve_upload_path(db.get(UploadedFile, source.uploaded_file_id).file_path)
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(b"Changed retained bytes")
        batch = _batch(db, historical)
        rows = {row.observation_id: row for row in batch.observations}
        assert rows[ids[0]].status == "safe"
        assert rows[ids[1]].status == "unresolved"
        assert rows[ids[1]].source_state == damage
        result = _apply(db, batch, plan, repair=True)
        db.commit()
        assert result["queued_job_ids"] == []
        assert db.get(Measurement, ids[0]).value_numeric == 9.25
        assert db.get(Measurement, ids[1]).measurement_metadata[REVIEW_KEY]["decision"] == "unresolved"


def _reviews(db, ids):
    return {
        str(point.observation_origin["row_index"]): point.measurement_metadata[REVIEW_KEY]
        for point in (db.get(Measurement, row) for row in ids)
    }


def test_a_unit_review_reaches_the_channel_points_it_covers(historical, client):
    run_id, workspace_id, plan, ids = historical
    other_run = UUID(create_run("unreviewed-neighbour"))
    ingest(client, "test-unit-resolution-key", "neighbour.csv",
           "Time (h),Glucose (mg/L)\n0,1000\n", str(other_run))
    kept = {"0": {"schema_version": 1, "decision": "withheld"}}
    earlier = {"schema_version": 1, "decision": "unresolved"}
    with SessionLocal() as db:
        db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == other_run)
        ).one().unit_review = kept
        db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).one().unit_review = {"7": earlier}
        db.commit()
        inventory = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30)
        batch = next(batch for batch in inventory.batches() if batch.run_id == run_id)
        assert _apply(db, batch, plan)["changed_observations"] == 2
        db.commit()
    with SessionLocal() as db:
        reviews = _reviews(db, ids)
        assert {review["decision"] for review in reviews.values()} == {"safe", "withheld"}
        assert db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).one().unit_review == {**reviews, "7": earlier}
        assert db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == other_run)
        ).one().unit_review == kept
        stored, rows = point_reasons(db, run_id, unit_evidence_fingerprints(db))
        assert stored == rows
        assert sorted(rows.values(), key=str) == [None, "observation_withheld"]
        rewrite_run_channels(db, run_id)
        assert db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
        ).one().unit_review == reviews


def test_an_unresolved_review_excludes_its_channel_point_as_its_row(historical):
    from app.services.upload_storage import resolve_upload_path

    run_id, _, plan, _ = historical
    with SessionLocal() as db:
        source = db.query(DataSource).one()
        resolve_upload_path(db.get(UploadedFile, source.uploaded_file_id).file_path).unlink()
        _apply(db, _batch(db, historical), plan)
        db.commit()
        stored, rows = point_reasons(db, run_id, unit_evidence_fingerprints(db))
    assert stored == rows
    assert sorted(rows.values(), key=str) == [None, "evidence_unresolved"]


@pytest.mark.parametrize("text_result", [False, True])
def test_retained_assay_evidence_is_admitted_without_inventing_a_value(historical, client, text_result):
    from app.services.scientific_eligibility import assay_ineligibility_reason

    run_id, _, plan, _ = historical
    headers = {"X-Api-Key": "test-unit-resolution-key"}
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
def test_inventory_separates_projection_aliases_and_orphan_rows(historical, source_link):
    _, workspace_id, plan, ids = historical
    with SessionLocal() as db:
        measurement = db.get(Measurement, ids[0])
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        sample = Sample(id=uuid4(), run_id=measurement.run_id, sample_code="Projection", sample_time_hours=0)
        db.add(sample)
        db.flush()
        projection = AssayResult(
            id=uuid4(), sample_id=sample.id, run_id=measurement.run_id,
            data_source_id=normalized.data_source_id if source_link else None,
            acquisition_id=measurement.acquisition_id,
            acquisition_source_segment_id=measurement.acquisition_source_segment_id,
            observation_origin=measurement.observation_origin, measurement_id=measurement.id,
            measurement_type_id=measurement.measurement_type_id, value_numeric=9.25,
        )
        orphan = Measurement(id=uuid4(), workspace_id=workspace_id,
                             measurement_type_id=measurement.measurement_type_id,
                             time_hours=0, value_numeric=3, quality="good")
        db.add_all([projection, orphan])
        db.flush()
        projection.measurement_id = None
        db.commit()
        batches = list(ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30).batches())
        assert readiness_counts(iter(batches)) == {
            "measurement.total": 3, "measurement.safe": 1, "measurement.repairable": 1,
            "measurement.unresolved": 1, "assay_projection.total": 1, "assay_projection.withheld": 1,
        }
        orphan_batch = next(batch for batch in batches if batch.run_id is None)
        assert orphan_batch.observations[0].action == "preserve"
        with pytest.raises(ValueError, match="orphan"):
            _apply(db, orphan_batch, plan)
        run_batch = next(batch for batch in batches if batch.run_id is not None)
        projection_row = next(row for row in run_batch.observations if row.kind == "assay_projection")
        assert projection_row.action == "preserve"


@pytest.mark.parametrize("count", [3, pytest.param(10001, marks=pytest.mark.scale)])
def test_inventory_keyset_pages_reconcile_without_exceeding_batch_budget(historical, count):
    from app.services.scientific_readiness import BATCH_SIZE

    run_id, workspace_id, plan, ids = historical
    with SessionLocal() as db:
        metric_id = db.get(Measurement, ids[0]).measurement_type_id
        for start in range(0, count, 1000):
            db.execute(insert(Measurement), [
                {"id": uuid4(), "workspace_id": workspace_id, "run_id": run_id,
                 "measurement_type_id": metric_id, "time_hours": index,
                 "value_numeric": index, "quality": "good"}
                for index in range(start, min(start + 1000, count))
            ])
        db.commit()
        batches = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30).batches()
        seen = set()
        total = 0
        for batch in batches:
            assert 0 < len(batch.observations) <= BATCH_SIZE
            for row in batch.observations:
                assert row.observation_id not in seen
                seen.add(row.observation_id)
                total += 1
        assert total == count + 2


def test_historical_metric_version_disagreement_remains_excluded(historical):
    run_id, _, plan, ids = historical
    with SessionLocal() as db:
        measurement = db.get(Measurement, ids[0])
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        measurement.measurement_type_version = normalized.measurement_type_version + 1
        db.commit()
        batch = _batch(db, historical)
        row = next(row for row in batch.observations if row.observation_id == ids[0])
        assert (row.status, row.action) == ("repairable", "reprocess")
        reason = measurement_ineligibility_reason(
            Measurement, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db),
        )
        assert db.scalar(select(reason).select_from(Measurement).join(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        ).where(Measurement.id == ids[0])) == "metric_lineage_mismatch"
        _apply(db, batch, plan)
        db.commit()
        assert db.get(Measurement, ids[0]).value_numeric == 9.25
        assert db.get(Measurement, ids[0]).measurement_metadata[REVIEW_KEY]["decision"] == "withheld"



def test_an_unconfirmed_mapping_is_repaired_by_reprocess_not_admitted_by_review(historical):
    _, _, _, ids = historical
    with SessionLocal() as db:
        normalized = db.get(MeasurementNormalized, db.get(Measurement, ids[0]).normalized_measurement_id)
        normalized.norm_metadata = {
            **normalized.norm_metadata, EVIDENCE_KEY: {"schema_version": 1, "mapping_confirmed": False},
        }
        db.commit()
        row = next(row for row in _batch(db, historical).observations if row.observation_id == ids[0])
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
        observations = db.scalars(
            select(Measurement).where(Measurement.run_id == run_id).order_by(Measurement.time_hours)
        ).all()
        normalized_ids = [row.normalized_measurement_id for row in observations]
        for normalized_id in normalized_ids:
            normalized = db.get(MeasurementNormalized, normalized_id)
            normalized.norm_metadata = {**normalized.norm_metadata, EVIDENCE_KEY: {
                **normalized.norm_metadata[EVIDENCE_KEY],
                "catalogue_fingerprint": SUPERSEDED_GLOBAL_DIGEST,
            }}
        for channel in db.scalars(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)):
            channel.unit_evidence = {
                **channel.unit_evidence, "catalogue_fingerprint": SUPERSEDED_GLOBAL_DIGEST,
            }
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id, normalized_ids


def _channel_evidence(db, run_id):
    return [channel.unit_evidence for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    )]


def _restamp(workspace_id, plan, *, apply):
    from app.db.database import engine
    from app.db.scientific_readiness import restamp_workspace

    return restamp_workspace(
        engine, workspace_id, plan,
        ctx=AuditContext(actor_name="Restamp test", source="test") if apply else None,
        reason="Superseded global digest" if apply else None,
    )


def test_superseded_evidence_that_still_holds_is_restamped_after_a_dry_run(superseded):
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    run_id, workspace_id, normalized_ids = superseded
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
        assert _channel_evidence(db, run_id) == [
            db.get(MeasurementNormalized, normalized_ids[0]).norm_metadata[EVIDENCE_KEY]
        ]
        assert _channel_evidence(db, run_id)[0]["catalogue_fingerprint"] != SUPERSEDED_GLOBAL_DIGEST
        assert [db.get(MeasurementNormalized, row).value_numeric for row in normalized_ids] == [1.0, 2.0]
        reason = measurement_ineligibility_reason(
            Measurement, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db),
        )
        assert db.execute(select(reason).select_from(Measurement).join(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        ).where(Measurement.run_id == run_id)).scalars().all() == [None, None]
    assert _restamp(workspace_id, plan, apply=True)["examined"] == 0


def test_catalogue_status_reports_only_the_selected_workspace(superseded, client):
    from app.models.domain import Role, Workspace, WorkspaceMembership

    _, workspace_id, _ = superseded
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
    key = {"X-Api-Key": "test-unit-resolution-key"}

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

    run_id, workspace_id, normalized_ids = superseded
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
        assert {
            db.get(MeasurementNormalized, row).norm_metadata[EVIDENCE_KEY]["catalogue_fingerprint"]
            for row in normalized_ids
        } == {SUPERSEDED_GLOBAL_DIGEST}
        assert [row["catalogue_fingerprint"] for row in _channel_evidence(db, run_id)] == [
            SUPERSEDED_GLOBAL_DIGEST
        ]


def test_a_channel_keeps_its_evidence_until_every_point_is_restamped(superseded):
    run_id, workspace_id, normalized_ids = superseded
    with SessionLocal() as db:
        db.get(MeasurementNormalized, normalized_ids[1]).original_value = 3000.0
        db.commit()
        plan = _glucose_plan(db)
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (1, {"unit_evidence_changed": 1})
    with SessionLocal() as db:
        assert [row["catalogue_fingerprint"] for row in _channel_evidence(db, run_id)] == [
            SUPERSEDED_GLOBAL_DIGEST
        ]


def test_stale_total_leaves_out_archived_workspaces(superseded):
    from app.models.domain import Workspace
    from app.services.scientific_catalog import stale_normalized_count

    _, workspace_id, _ = superseded
    with SessionLocal() as db:
        assert stale_normalized_count(db) == 2
        db.get(Workspace, workspace_id).status = "archived"
        db.commit()
        assert stale_normalized_count(db) == 0


def test_restamp_counts_stale_rows_without_a_curated_measurement(superseded):
    run_id, workspace_id, normalized_ids = superseded
    with SessionLocal() as db:
        db.execute(text("DELETE FROM measurements WHERE normalized_measurement_id = :id"),
                   {"id": normalized_ids[1]})
        db.commit()
        plan = _glucose_plan(db)
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["examined"], report["restamped"]) == (1, 1)
    assert report["still_stale"] == {"uncurated": 1}


def test_unitless_rows_are_restamped_when_their_canonical_target_changes(superseded, client):
    from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    _, workspace_id, _ = superseded
    run_id = UUID(create_run("unitless-target-change"))
    ingest(client, "test-unit-resolution-key", "unitless.csv",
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
        reason = measurement_ineligibility_reason(
            Measurement, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db),
        )
        assert db.execute(select(reason).select_from(Measurement).join(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        ).where(Measurement.run_id == run_id)).scalars().all() == ["reported_unit_missing"] * 4
