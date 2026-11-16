"""A unit review is written to the channel row that stores the reviewed points."""

import json
from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import Text, cast, func, select, text

from app.db.database import SessionLocal
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UnitAlias,
    UploadedFile,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_readiness import ReadinessBatch
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.measurement_channels import record_point_reviews
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import EVIDENCE_KEY, REVIEW_KEY
from app.services.scientific_readiness import (
    ReadinessInventory,
    ReadinessRecord,
    apply_readiness_batch,
    readiness_digest,
)
from app.services.upload_storage import resolve_upload_path
from tests.channel_eligibility_fixtures import point_reasons, rewrite_run_channels
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = pytest.mark.integration

BATCH_OBSERVATIONS = 1000


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "uploads"))
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    return api_key


def _unreviewed_run(client, api_key, name: str, points: int) -> UUID:
    rows = "".join(f"{row},{1000 + row}\n" for row in range(points))
    return _unreviewed_source(client, api_key, name, f"Time (h),Glucose (mg/L)\n{rows}")


def _unreviewed_source(client, api_key, name: str, content: str) -> UUID:
    run_id = UUID(create_run(name))
    detail = ingest(client, api_key, f"{name}.csv", content, str(run_id))
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        db.execute(
            text(
                "UPDATE measurements_normalized SET norm_metadata = norm_metadata - :key "
                "WHERE data_source_id IN (SELECT id FROM data_sources WHERE run_id = :run)"
            ),
            {"key": EVIDENCE_KEY, "run": run_id},
        )
        db.query(MetricMapping).update({"is_confirmed": True})
        db.query(MeasurementChannel).filter_by(run_id=run_id).update({"unit_evidence": None})
        db.commit()
    return run_id


def _plan(db) -> PilotCataloguePlan:
    metrics = db.scalars(select(MeasurementType)).all()
    units = db.scalars(select(Unit)).all()
    metric = next(row for row in metrics if row.code == "glucose")
    source = next(row for row in units if row.symbol == "mg/L")
    return PilotCataloguePlan.model_validate_json(json.dumps({
        "schema_version": 2,
        "expected_catalogue_digest": catalogue_snapshot(
            metrics, units, db.scalars(select(UnitAlias)).all(),
        )["catalogue_digest"],
        "reviewer": "Synthetic test fixture",
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "metrics": [{"metric_id": str(metric.id), "canonical_unit_id": str(metric.default_unit_id),
                     "absent_unit": "withhold", "source_unit_ids": [str(source.id)],
                     "rationale": "Synthetic conversion oracle", "conversions": []}],
    }))


def _review_run(run_id: UUID) -> int:
    """Apply a review to the run's observations in id order and return the batch count."""
    with SessionLocal() as db:
        plan = _plan(db)
        workspace_id = db.get(Run, run_id).workspace_id
        ids = db.scalars(
            select(Measurement.id).where(Measurement.run_id == run_id).order_by(Measurement.id)
        ).all()
    batches = 0
    for start in range(0, len(ids), BATCH_OBSERVATIONS):
        with SessionLocal() as db:
            inventory = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 120)
            batch = ReadinessBatch(
                schema_version=1,
                workspace_id=workspace_id,
                run_id=run_id,
                expected_data_revision=str(db.get(Run, run_id).data_revision),
                catalogue_fingerprint=inventory.catalogue_fingerprint,
                plan_digest=inventory.plan_digest,
                observations=[
                    inventory.classify(ReadinessRecord(*values))
                    for values in db.execute(
                        inventory.measurement_query()
                        .where(Measurement.id.in_(ids[start:start + BATCH_OBSERVATIONS]))
                        .order_by(Measurement.id)
                    ).all()
                ],
            )
            apply_readiness_batch(
                db, batch, plan, expected_digest=readiness_digest(batch.model_dump(mode="json")),
                ctx=AuditContext(actor_name="Review test", source="test"),
                reason="Reviewed synthetic evidence", enqueue_repair=False,
                deadline=monotonic() + 120,
            )
            db.commit()
        batches += 1
    return batches


def _unconverted(db, run_id: UUID, row_index: int) -> None:
    point = next(
        point for point in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
        if point.observation_origin["row_index"] == row_index
    )
    db.get(MeasurementNormalized, point.normalized_measurement_id).value_numeric = 5000.0
    db.commit()


def _channel(db, run_id: UUID, column: str = "Glucose (mg/L)") -> MeasurementChannel:
    return db.scalars(select(MeasurementChannel).where(
        MeasurementChannel.run_id == run_id, MeasurementChannel.column_name == column,
    )).one()


def _reasons_by_row(db, run_id: UUID) -> list:
    stored, rows = point_reasons(db, run_id, unit_evidence_fingerprints(db))
    assert stored == rows
    return [reason for _, reason in sorted((row, reason) for (_, row), reason in rows.items())]


def _groups(db, run_id: UUID) -> dict:
    return {
        group["decision"]: group["rows"] for group in _channel(db, run_id).unit_review["groups"]
    }


def test_a_fully_reviewed_long_channel_stores_a_small_unit_review(api_key, client):
    run_id = _unreviewed_run(client, api_key, "long-channel", 100_000)
    assert _review_run(run_id) == 100
    with SessionLocal() as db:
        size = db.scalar(
            select(func.octet_length(cast(MeasurementChannel.unit_review, Text)))
            .where(MeasurementChannel.run_id == run_id)
        )
        assert size < 16_000, size
        assert set(_reasons_by_row(db, run_id)) == {None}


def test_mixed_decisions_of_one_batch_reach_the_channel_points_they_cover(api_key, client):
    run_id = _unreviewed_run(client, api_key, "mixed-decisions", 4)
    neighbour = _unreviewed_run(client, api_key, "unreviewed-neighbour", 1)
    kept = {"schema_version": 2, "groups": [
        {"decision": "withheld", "manifest_digests": [], "rows": [[0, 0]]},
    ]}
    with SessionLocal() as db:
        _unconverted(db, run_id, 2)
        _channel(db, neighbour).unit_review = kept
        db.commit()
    assert _review_run(run_id) == 1
    with SessionLocal() as db:
        assert _reasons_by_row(db, run_id) == [None, None, "observation_withheld", None]
        assert _groups(db, run_id) == {"safe": [[0, 1], [3, 3]], "withheld": [[2, 2]]}
        assert _channel(db, neighbour).unit_review == kept
        written = _channel(db, run_id).unit_review
        digests = {
            point.measurement_metadata[REVIEW_KEY]["manifest_digest"]
            for point in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
        }
        assert [group["manifest_digests"] for group in written["groups"]] == [list(digests)] * 2
        rewrite_run_channels(db, run_id)
        assert _channel(db, run_id).unit_review == written


def test_a_review_of_one_column_leaves_the_other_columns_of_its_rows_unreviewed(api_key, client):
    run_id = _unreviewed_source(
        client, api_key, "two-columns",
        "Time (h),Glucose (mg/L),OD 600\n0,1000,0.10\n1,1001,0.25\n",
    )
    assert _review_run(run_id) == 1
    with SessionLocal() as db:
        assert _channel(db, run_id, "OD 600").row_index == [0, 1]
        assert _channel(db, run_id, "OD 600").unit_review is None
        assert _groups(db, run_id) == {"safe": [[0, 1]]}


def test_reviewed_points_either_side_of_rows_the_channel_lacks_share_one_range(api_key, client):
    run_id = _unreviewed_source(
        client, api_key, "blank-cells",
        "Time (h),Glucose (mg/L),OD 600\n"
        "0,1000,0.10\n1,,0.20\n2,1002,0.30\n3,,0.40\n4,1004,0.50\n",
    )
    _review_run(run_id)
    with SessionLocal() as db:
        assert _channel(db, run_id).row_index == [0, 2, 4]
        assert _groups(db, run_id) == {"safe": [[0, 4]]}
        stored, rows = point_reasons(db, run_id, unit_evidence_fingerprints(db))
        assert stored == rows
        assert [stored[(_channel(db, run_id).acquisition_source_segment_id, row)] for row in (0, 2, 4)] == [None] * 3


def test_a_later_review_moves_its_point_to_the_new_decision(api_key, client):
    run_id = _unreviewed_run(client, api_key, "later-review", 4)
    with SessionLocal() as db:
        _unconverted(db, run_id, 2)
    _review_run(run_id)
    with SessionLocal() as db:
        source = db.scalars(select(DataSource).where(DataSource.run_id == run_id)).one()
        resolve_upload_path(db.get(UploadedFile, source.uploaded_file_id).file_path).unlink()
    _review_run(run_id)
    with SessionLocal() as db:
        assert _reasons_by_row(db, run_id) == [None, None, "evidence_unresolved", None]
        assert _groups(db, run_id) == {"safe": [[0, 1], [3, 3]], "unresolved": [[2, 2]]}


def test_a_review_inside_a_reviewed_range_splits_the_range(api_key, client):
    run_id = _unreviewed_run(client, api_key, "split-range", 6)
    _review_run(run_id)
    with SessionLocal() as db:
        assert _groups(db, run_id) == {"safe": [[0, 5]]}
        inside = [
            point for point in db.scalars(select(Measurement).where(Measurement.run_id == run_id))
            if point.observation_origin["row_index"] in (2, 3)
        ]
        for point in inside:
            point.measurement_metadata = {**point.measurement_metadata, REVIEW_KEY: {
                **point.measurement_metadata[REVIEW_KEY], "decision": "withheld",
            }}
        db.flush()
        record_point_reviews(db, inside)
        db.commit()
        assert _groups(db, run_id) == {"safe": [[0, 1], [4, 5]], "withheld": [[2, 3]]}
        assert _reasons_by_row(db, run_id) == [
            None, None, "observation_withheld", "observation_withheld", None, None,
        ]
