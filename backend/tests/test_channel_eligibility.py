"""A stored channel decides each point's unit eligibility as its curated rows do."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementChannel, MeasurementNormalized, MeasurementType
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import EVIDENCE_KEY, UnitFingerprints
from app.services.stored_channel_eligibility import stored_channel_ineligibility
from tests.channel_eligibility_fixtures import point_reasons, rewrite_run_channels
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = pytest.mark.integration


@pytest.fixture
def run_id(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    run_id = UUID(create_run("channel-eligibility"))
    detail = ingest(
        client, api_key, "eligibility.csv",
        "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n2,3000\n", str(run_id),
    )
    assert detail["status"] == "completed", detail
    return run_id


def _evidence(normalized, **changes):
    normalized.norm_metadata = {
        **normalized.norm_metadata,
        EVIDENCE_KEY: {**normalized.norm_metadata[EVIDENCE_KEY], **changes},
    }


def _unconfirmed(point, normalized):
    _evidence(normalized, mapping_resolution_method="fuzzy", mapping_confirmed=False)


def _unresolved(point, normalized):
    normalized.unit_resolution = "explicit_unresolved"


def _incompatible(point, normalized):
    normalized.unit_resolution = "incompatible"


def _absent(point, normalized):
    normalized.unit_resolution = "absent"


def _no_source_unit(point, normalized):
    normalized.original_unit_id = None


def _no_canonical_unit(point, normalized):
    normalized.unit_id = None
    point.unit_id = None


def _no_evidence(point, normalized):
    metadata = dict(normalized.norm_metadata)
    del metadata[EVIDENCE_KEY]
    normalized.norm_metadata = metadata


def _superseded_evidence(point, normalized):
    _evidence(normalized, catalogue_fingerprint="0" * 64)


def _other_metric_version(point, normalized):
    normalized.measurement_type_version += 1
    point.measurement_type_version += 1


def _default_unit(point, normalized):
    normalized.unit_resolution = "absent_default"
    normalized.original_unit_id = None
    normalized.norm_metadata = {**normalized.norm_metadata, "unit_assumption": "metric_default"}
    _evidence(
        normalized, source_unit_id=None, unit_resolution="absent_default",
        unit_origin="metric_default",
    )


def _stored_as(db, run_id, change):
    for point in db.scalars(select(Measurement).where(Measurement.run_id == run_id)):
        change(point, db.get(MeasurementNormalized, point.normalized_measurement_id))
    rewrite_run_channels(db, run_id)
    db.commit()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda point, normalized: None, None),
        (_unconfirmed, "mapping_unconfirmed"),
        (_unresolved, "reported_unit_unresolved"),
        (_incompatible, "reported_unit_incompatible"),
        (_absent, "reported_unit_missing"),
        (_no_source_unit, "reported_unit_missing"),
        (_no_canonical_unit, "canonical_unit_missing"),
        (_no_evidence, "unit_evidence_unreviewed"),
        (_superseded_evidence, "unit_evidence_unreviewed"),
        (_other_metric_version, "unit_evidence_unreviewed"),
        (_default_unit, "reported_unit_missing"),
    ],
)
def test_a_stored_channel_gives_every_point_its_row_reason(run_id, change, reason):
    with SessionLocal() as db:
        _stored_as(db, run_id, change)
        stored, rows = point_reasons(db, run_id, unit_evidence_fingerprints(db))
    assert stored == rows
    assert list(rows.values()) == [reason] * 3


def test_an_adopted_metric_default_is_admitted_from_the_channel_as_from_its_rows(run_id):
    with SessionLocal() as db:
        _stored_as(db, run_id, _default_unit)
        channel = db.scalars(select(MeasurementChannel)).one()
        adopting = UnitFingerprints(
            unit_evidence_fingerprints(db),
            adopt_canonical={str(channel.measurement_type_id): str(channel.unit_id)},
        )
        stored, rows = point_reasons(db, run_id, adopting)
        other_unit = UnitFingerprints(
            adopting, adopt_canonical={str(channel.measurement_type_id): str(channel.id)},
        )
        refused, refused_rows = point_reasons(db, run_id, other_unit)
    assert stored == rows
    assert list(rows.values()) == [None] * 3
    assert refused == refused_rows
    assert list(refused_rows.values()) == ["reported_unit_missing"] * 3


def test_a_channel_names_only_the_points_whose_review_changes_their_reason(run_id):
    with SessionLocal() as db:
        _stored_as(db, run_id, _no_evidence)
        channel = db.scalars(select(MeasurementChannel)).one()
        fingerprints = unit_evidence_fingerprints(db)
        target = {
            "schema_version": 1,
            "normalized_id": str(channel.id),
            "metric_id": str(channel.measurement_type_id),
            "unit_id": str(channel.unit_id),
            "metric_version": channel.measurement_type_version,
        }
        channel.unit_review = {
            "0": {**target, "decision": "withheld"},
            "1": {**target, "decision": "withheld", "unit_id": str(channel.id)},
        }
        decided = stored_channel_ineligibility(channel, unit_fingerprints=fingerprints)
    assert decided.reason == "unit_evidence_unreviewed"
    assert decided.reviewed == {0: "observation_withheld"}
