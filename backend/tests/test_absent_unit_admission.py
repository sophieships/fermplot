"""A blank unit adopts the metric's canonical unit only where the active plan says so."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementNormalized, MeasurementType, Unit
from app.services.measurement_channels import follow_restamped_evidence
from tests.unit_resolution_support import (
    activate_ph_plan,
    create_run,
    ingest,
    normalized_rows,
    prepare_ingest_env,
    run_data_admission,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "pH"))
        ph.is_reviewed = True
        db.commit()
    return api_key


def _unconfirmed_fuzzy(run_id: str, column: str) -> None:
    with SessionLocal() as db:
        rows = normalized_rows(run_id, column)
        for row in rows:
            normalized = db.get(MeasurementNormalized, row.id)
            evidence = {**normalized.norm_metadata["scientific_unit_evidence"],
                        "mapping_resolution_method": "fuzzy", "mapping_confirmed": False}
            normalized.norm_metadata = {**normalized.norm_metadata,
                                        "scientific_unit_evidence": evidence}
        db.flush()
        follow_restamped_evidence(
            db, {(row.job_id, row.acquisition_source_segment_id) for row in rows}
        )
        db.commit()


def test_a_blank_ph_unit_with_an_exact_mapping_is_admitted_when_the_plan_adopts_ph(
    api_key, client
):
    run_id = create_run("blank-ph-adopted")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n1,6.9\n", run_id)
    assert run_data_admission(client, api_key, run_id) == ({}, [("ph", "reported_unit_missing", 2)])

    activate_ph_plan("adopt_canonical")

    assert run_data_admission(client, api_key, run_id) == ({"ph": [6.8, 6.9]}, [])


def test_a_blank_ph_unit_from_an_unconfirmed_fuzzy_mapping_stays_unconfirmed(api_key, client):
    run_id = create_run("blank-ph-fuzzy")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n", run_id)
    _unconfirmed_fuzzy(run_id, "pH")

    activate_ph_plan("adopt_canonical")

    assert run_data_admission(client, api_key, run_id) == ({}, [("ph", "mapping_unconfirmed", 1)])


def test_a_blank_unit_on_a_withhold_metric_stays_withheld(api_key, client):
    run_id = create_run("blank-ph-withheld")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n", run_id)

    activate_ph_plan("withhold")

    assert run_data_admission(client, api_key, run_id) == ({}, [("ph", "reported_unit_missing", 1)])
