"""Readiness review of assay results and assay projections beside the measurements."""

from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AssayResult, Measurement, Sample
from app.services.acquisitions import source_cell_origin
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_readiness import ReadinessInventory, readiness_counts
from tests.scientific_readiness_fixtures import _apply, _batch, _channel
from tests.scientific_readiness_fixtures import historical as historical
from tests.unit_resolution_support import ingest, keyed
from tests.unit_resolution_support import ingest_auth as ingest_auth
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration


def _assay(client, auth, run_id, unit, **value) -> UUID:
    headers = {"Authorization": auth}
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={"sample_code": "Readiness assay", "sample_time_hours": 1},
    )
    assert sample.status_code == 201, sample.text
    result = client.post(
        f"/api/samples/{sample.json()['result']['id']}/assay-results",
        headers=keyed(headers),
        json={"measurement_type_code": "glucose", "unit_symbol": unit, **value},
    )
    assert result.status_code == 201, result.text
    return UUID(result.json()["result"]["id"])


@pytest.mark.parametrize("text_result", [False, True])
def test_retained_assay_evidence_is_admitted_without_inventing_a_value(
    ingest_auth, historical, client, text_result
):
    from app.services.scientific_eligibility import assay_ineligibility_reason

    run_id, _, plan = historical
    value = {"value_text": "Below detection"} if text_result else {"value_numeric": 1000}
    assay_id = _assay(client, ingest_auth, run_id, "mg/L", **value)
    with SessionLocal() as db:
        assay = db.get_one(AssayResult, assay_id)
        assay.result_metadata = {}
        db.commit()
        batch = _batch(db, historical)
        reviewed = next(row for row in batch.observations if row.kind == "assay")
        assert (reviewed.status, reviewed.action) == ("safe", "admit")
        _apply(db, batch, plan)
        db.commit()
        assay = db.get_one(AssayResult, assay.id)
        assert assay.canonical_value_numeric == (None if text_result else 1)
        reason = db.scalar(
            select(
                assay_ineligibility_reason(
                    AssayResult, unit_fingerprints=unit_evidence_fingerprints(db)
                )
            ).where(AssayResult.id == assay.id)
        )
        assert reason is None


@pytest.mark.parametrize(
    ("unit", "canonical"),
    [("g/L", 1000.0), ("mg/L", 5.0)],
    ids=["unapproved-unit", "unexplained-value"],
)
def test_an_assay_whose_unit_or_canonical_value_is_unexplained_stays_withheld(
    ingest_auth, historical, client, unit, canonical
):
    assay_id = _assay(client, ingest_auth, historical[0], unit, value_numeric=1000)
    with SessionLocal() as db:
        assay = db.get_one(AssayResult, assay_id)
        assay.result_metadata, assay.canonical_value_numeric = {}, canonical
        db.commit()
        reviewed = next(row for row in _batch(db, historical).observations if row.kind == "assay")
    assert (reviewed.status, reviewed.action) == ("withheld", "contain")


@pytest.mark.parametrize("decision", ["safe", "withheld"])
def test_correcting_a_reported_value_keeps_the_unit_review(
    ingest_auth, historical, client, decision
):
    run_id, _, plan = historical
    assay_id = _assay(client, ingest_auth, run_id, "mg/L", value_numeric=1000)
    with SessionLocal() as db:
        assay = db.get_one(AssayResult, assay_id)
        assay.result_metadata = {}
        if decision == "withheld":
            assay.canonical_value_numeric = 5
        db.commit()
        _apply(db, _batch(db, historical), plan)
        db.commit()
        review = (db.get_one(AssayResult, assay_id).result_metadata or {})["scientific_unit_review"]
        assert review["decision"] == decision

    headers = {"Authorization": ingest_auth}
    corrected = client.post(
        f"/api/assay-results/{assay_id}/corrections",
        headers=keyed(headers),
        json={"value_numeric": 2000, "reason": "Checked instrument output"},
    )
    assert corrected.status_code == 200, corrected.text
    chart = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v2", "metrics": ["glucose"]},
        headers=headers,
    )
    assert chart.status_code == 200, chart.text
    data = chart.json()
    if decision == "safe":
        assert [
            result["canonical_value_numeric"]
            for result in decode_assay_groups(data["assay_results"])
        ] == [2]
    else:
        assert data["assay_results"] == []
        assert (
            data["assay_eligibility_exclusions"][0]["ineligibility_reason"]
            == "observation_withheld"
        )
    with SessionLocal() as db:
        assay = db.get_one(AssayResult, assay_id)
        assert (assay.result_metadata or {})["scientific_unit_review"]["decision"] == decision
        assert assay.canonical_value_numeric == 2


@pytest.mark.parametrize("source_link", [True, False])
def test_inventory_counts_projection_aliases_apart_from_measurements(historical, source_link):
    run_id, workspace_id, plan = historical
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        sample = Sample(id=uuid4(), run_id=run_id, sample_code="Projection", sample_time_hours=0)
        db.add(sample)
        db.flush()
        projection = AssayResult(
            id=uuid4(),
            sample_id=sample.id,
            run_id=run_id,
            data_source_id=channel.data_source_id if source_link else None,
            acquisition_id=channel.acquisition_id,
            acquisition_source_segment_id=channel.acquisition_source_segment_id,
            observation_origin=source_cell_origin(channel.data_source_id, 0, channel.column_name),
            measurement_id=db.scalars(
                select(Measurement.id)
                .where(Measurement.run_id == run_id)
                .order_by(Measurement.time_hours)
            ).first(),
            measurement_type_id=channel.measurement_type_id,
            value_numeric=9.25,
        )
        db.add(projection)
        db.flush()
        projection.measurement_id = None
        db.commit()
        batches = list(
            ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30).batches()
        )
        assert readiness_counts(iter(batches)) == {
            "measurement.total": 2,
            "measurement.safe": 2,
            "assay_projection.total": 1,
            "assay_projection.withheld": 1,
        }
        (run_batch,) = batches
        projection_row = next(
            row for row in run_batch.observations if row.kind == "assay_projection"
        )
        assert projection_row.action == "preserve"


def test_an_assay_file_result_under_another_metric_version_is_repaired_not_admitted(
    ingest_auth, historical, client
):
    run_id, _, _ = historical
    ingest(
        client,
        ingest_auth,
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
