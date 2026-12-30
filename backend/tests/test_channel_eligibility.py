"""A stored channel decides each point's unit eligibility."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, Unit
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_eligibility import UnitFingerprints
from app.services.stored_channel_eligibility import stored_channel_ineligibility
from app.workers.ingestion import IngestionWorker
from tests.channel_eligibility_fixtures import channel_point_reasons
from tests.unit_resolution_support import (
    activate_ph_plan,
    channel_rows,
    create_run,
    ingest,
    keyed,
    mapping_for,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def run_id(requires_postgres, monkeypatch, tmp_path, client):
    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    run_id = UUID(create_run("channel-eligibility"))
    detail = ingest(
        client,
        auth,
        "eligibility.csv",
        "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n2,3000\n",
        str(run_id),
    )
    assert detail["status"] == "completed", detail
    return run_id


def _evidence(channel: MeasurementChannel, **changes) -> None:
    channel.unit_evidence = {**(channel.unit_evidence or {}), **changes}


def _unconfirmed(channel: MeasurementChannel) -> None:
    _evidence(channel, mapping_resolution_method="fuzzy", mapping_confirmed=False)


def _incomplete_schema(channel: MeasurementChannel) -> None:
    _evidence(
        channel,
        mapping_resolution_method="profile",
        mapping_confirmed=False,
        specified_schema_digest="invalid",
    )


def _unresolved(channel: MeasurementChannel) -> None:
    channel.unit_resolution = "explicit_unresolved"


def _incompatible(channel: MeasurementChannel) -> None:
    channel.unit_resolution = "incompatible"


def _absent(channel: MeasurementChannel) -> None:
    channel.unit_resolution = "absent"


def _no_source_unit(channel: MeasurementChannel) -> None:
    channel.source_unit_id = None
    channel.source_value = None


def _no_canonical_unit(channel: MeasurementChannel) -> None:
    channel.unit_id = None
    channel.source_value = None


def _no_evidence(channel: MeasurementChannel) -> None:
    channel.unit_evidence = None


def _superseded_evidence(channel: MeasurementChannel) -> None:
    _evidence(channel, catalogue_fingerprint="0" * 64)


def _other_evidence_schema(channel: MeasurementChannel) -> None:
    _evidence(channel, schema_version=2)


def _other_metric_version(channel: MeasurementChannel) -> None:
    assert channel.measurement_type_version is not None
    channel.measurement_type_version += 1


def _default_unit(channel: MeasurementChannel) -> None:
    channel.unit_resolution = "absent_default"
    channel.source_unit_id = None
    channel.source_value = None
    _evidence(
        channel,
        source_unit_id=None,
        unit_resolution="absent_default",
        unit_origin="metric_default",
    )


STORED = {
    _unconfirmed: "mapping_unconfirmed",
    _incomplete_schema: "mapping_unconfirmed",
    _unresolved: "reported_unit_unresolved",
    _incompatible: "reported_unit_incompatible",
    _absent: "reported_unit_missing",
    _no_source_unit: "reported_unit_missing",
    _no_canonical_unit: "canonical_unit_missing",
    _no_evidence: "unit_evidence_unreviewed",
    _superseded_evidence: "unit_evidence_unreviewed",
    _other_evidence_schema: "unit_evidence_unreviewed",
    _other_metric_version: "unit_evidence_unreviewed",
    _default_unit: "reported_unit_missing",
}


def _stored_as(db, run_id, change):
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        change(channel)
    db.commit()


def test_a_stored_channel_gives_every_point_its_eligibility_reason(run_id):
    reasons = {}
    with SessionLocal() as db:
        fingerprints = unit_evidence_fingerprints(db)
        channel = db.scalars(select(MeasurementChannel)).one()
        assert set(channel_point_reasons(db, run_id, fingerprints).values()) == {None}
        for change in STORED:
            change(channel)
            db.flush()
            stored = channel_point_reasons(db, run_id, fingerprints)
            assert len(stored) == 3
            reasons[change] = set(stored.values())
            db.rollback()
    assert reasons == {change: {reason} for change, reason in STORED.items()}


def test_an_adopted_metric_default_is_admitted_from_the_channel(run_id):
    with SessionLocal() as db:
        _stored_as(db, run_id, _default_unit)
        channel = db.scalars(select(MeasurementChannel)).one()
        adopting = UnitFingerprints(
            unit_evidence_fingerprints(db),
            adopt_canonical={str(channel.measurement_type_id): str(channel.unit_id)},
        )
        stored = channel_point_reasons(db, run_id, adopting)
        other_unit = UnitFingerprints(
            adopting,
            adopt_canonical={str(channel.measurement_type_id): str(channel.id)},
        )
        refused = channel_point_reasons(db, run_id, other_unit)
    assert list(stored.values()) == [None] * 3
    assert list(refused.values()) == ["reported_unit_missing"] * 3


def test_an_ingested_metric_default_is_withheld_until_plan_adopts_canonical(
    requires_postgres, monkeypatch, tmp_path, client
):
    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        ph.is_reviewed = True
        db.commit()
    run = create_run("assumed-unit")
    detail = ingest(client, auth, "ph.csv", "Time (h),pH\n0,6.8\n1,6.9\n", run)
    assert detail["status"] == "completed", detail
    run_id = UUID(run)
    (channel,) = channel_rows(run, "pH")
    assert channel.source_unit_id is None
    assert channel.unit_evidence is not None
    assert channel.unit_evidence["unit_origin"] == "metric_default"
    with SessionLocal() as db:
        withheld = channel_point_reasons(db, run_id, unit_evidence_fingerprints(db))
    activate_ph_plan("adopt_canonical")
    with SessionLocal() as db:
        adopted = channel_point_reasons(db, run_id, unit_evidence_fingerprints(db))
    assert list(withheld.values()) == ["reported_unit_missing"] * 2
    assert list(adopted.values()) == [None] * 2


def test_reprocess_records_a_new_default_for_a_confirmed_unitless_mapping(
    requires_postgres, monkeypatch, tmp_path, client
):
    auth = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = None
        ph.is_reviewed = True
        db.commit()
    run = create_run("adopted-after-confirmation")
    detail = ingest(client, auth, "ph.csv", "Time (h),pH\n0,6.8\n1,6.9\n", run)
    headers = {"Authorization": auth}
    mapping = mapping_for(run, "pH")
    response = client.patch(
        f"/api/metric-mappings/{mapping.id}", json={"confirm": True}, headers=keyed(headers)
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        db.commit()
    activate_ph_plan("adopt_canonical")
    response = client.post(
        f"/api/ingestions/{detail['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job is not None and job.status == "completed", job

    mapping = mapping_for(run, "pH")
    assert (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin) == (None, "absent", None)
    with SessionLocal() as db:
        stored = channel_point_reasons(db, UUID(run), unit_evidence_fingerprints(db))
    assert list(stored.values()) == [None, None]


def test_a_channel_names_only_the_points_whose_review_changes_their_reason(run_id):
    with SessionLocal() as db:
        _stored_as(db, run_id, _no_evidence)
        channel = db.scalars(select(MeasurementChannel)).one()
        fingerprints = unit_evidence_fingerprints(db)
        target = {
            "decision": "withheld",
            "metric_id": str(channel.measurement_type_id),
            "unit_id": str(channel.unit_id),
            "metric_version": channel.measurement_type_version,
        }
        channel.unit_review = {
            "schema_version": 2,
            "groups": [
                {**target, "manifest_digests": [], "rows": [[0, 0]]},
                {**target, "unit_id": str(channel.id), "manifest_digests": [], "rows": [[1, 2]]},
            ],
        }
        decided = stored_channel_ineligibility(channel, unit_fingerprints=fingerprints)
    assert decided.reason == "unit_evidence_unreviewed"
    assert decided.reviewed == ((0, 0, "observation_withheld"),)
    assert [decided.at(row) for row in range(3)] == [
        "observation_withheld",
        "unit_evidence_unreviewed",
        "unit_evidence_unreviewed",
    ]
