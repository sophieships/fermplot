"""The 2026-10-14 canonical-unit plan gives OD600 and pH the dimensionless unit "1" (#1264)."""

from pathlib import Path

import pytest

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
from app.db.database import SessionLocal
from tests.unit_resolution_support import create_run, prepare_ingest_env

PLAN = Path(__file__).resolve().parents[2] / "docs/ops/canonical-unit-plan-20261014.json"


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _sample_with_assays(client, headers, run_id):
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 12},
        headers=headers,
    )
    assert sample.status_code == 201, sample.text
    written = []
    for code, value in (("od_600", 4.2), ("ph", 6.85)):
        response = client.post(
            f"/api/samples/{sample.json()['id']}/assay-results",
            json={"measurement_type_code": code, "unit_symbol": "1", "value_numeric": value},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        written.append(response.json())
    return written


def _science(client, headers, run_id):
    response = client.get(
        f"/api/runs/{run_id}/data",
        params={"series_representation": "acquisition-v1"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.integration
def test_od600_and_ph_assays_in_unit_1_are_charted_after_the_plan(ingest_env, client):
    headers = {"X-Api-Key": ingest_env}
    before_run = create_run("od600-ph-before-plan")
    _sample_with_assays(client, headers, before_run)
    before = _science(client, headers, before_run)
    assert before["assay_results"] == []
    assert sum(row["count"] for row in before["assay_eligibility_exclusions"]) == 2

    plan = CanonicalUnitPlan.model_validate_json(PLAN.read_text())
    with SessionLocal() as db:
        report = adopt_canonical_units(db, plan, actor="plan test", apply=True)
        db.commit()
    assert report["catalog_changes"] == [{"code": "od_600", "unit": "1"}, {"code": "ph", "unit": "1"}]

    run_id = create_run("od600-ph-after-plan")
    written = _sample_with_assays(client, headers, run_id)
    assert [(row["canonical_value_numeric"], row["canonical_unit_symbol"]) for row in written] == [
        (4.2, "1"), (6.85, "1"),
    ]
    science = _science(client, headers, run_id)
    assert science["assay_eligibility_exclusions"] == []
    charted = sorted(
        (row["metric_code"], row["descriptor"]["unit_symbol"], row["canonical_value_numeric"])
        for row in science["assay_results"]
    )
    assert charted == [("od_600", "1", 4.2), ("ph", "1", 6.85)]

    with SessionLocal() as db:
        repeat = adopt_canonical_units(db, plan, actor="plan test", apply=True)
        db.commit()
    assert repeat["catalog_changes"] == []
    assert repeat["changed_runs"] == 0
