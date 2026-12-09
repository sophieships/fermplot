"""A blank unit adopts the metric's canonical unit only where the active plan says so."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, Unit
from tests.unit_resolution_support import (
    activate_ph_plan,
    create_run,
    ingest,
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
        for channel in db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.run_id == UUID(run_id),
                MeasurementChannel.column_name == column,
            )
        ):
            channel.unit_evidence = {
                **channel.unit_evidence,
                "mapping_resolution_method": "fuzzy",
                "mapping_confirmed": False,
            }
        db.commit()


def test_plan_activation_changes_the_immutable_run_data_address(api_key, client, monkeypatch):
    monkeypatch.setenv("IMAGE_TAG", "sha-plan")
    run_id = create_run("blank-ph-adopted")
    ingest(client, api_key, "ph.csv", "Time (h),pH\n0,6.8\n1,6.9\n", run_id)
    detail_url = f"/api/runs/{run_id}"
    data_url = f"{detail_url}/data"
    headers = {"Authorization": api_key}

    def pins(detail):
        return {
            "series_representation": "acquisition-v2",
            "rev": detail["data_revision"],
            "catalog": detail["catalog_fingerprint"],
            "release": detail["server_release"],
        }

    def compare(pinned):
        return client.post(
            "/api/runs/compare",
            json={
                "run_ids": [run_id],
                "series_representation": "acquisition-v2",
                "expected_revisions": [{"run_id": run_id, "expected_data_revision": pinned["rev"]}],
                "expected_catalog_fingerprint": pinned["catalog"],
            },
            headers=headers,
        )

    first = client.get(detail_url, headers=headers)
    assert first.status_code == 200, first.text
    old_pins = pins(first.json())
    before = client.get(data_url, params=old_pins, headers=headers)
    assert before.status_code == 200, before.text
    assert before.headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert before.json()["variables"] == []
    assert [row["ineligibility_reason"] for row in before.json()["eligibility_exclusions"]] == [
        "reported_unit_missing"
    ]
    compared_before = compare(old_pins)
    assert compared_before.status_code == 200, compared_before.text

    activate_ph_plan("adopt_canonical")

    stale = client.get(data_url, params=old_pins, headers=headers)
    assert stale.status_code == 409, stale.text
    assert stale.headers["Cache-Control"] == "private, no-store"
    second = client.get(detail_url, headers={**headers, "If-None-Match": first.headers["ETag"]})
    assert second.status_code == 200, second.text
    new_pins = pins(second.json())
    assert new_pins["rev"] == old_pins["rev"]
    assert new_pins["catalog"] != old_pins["catalog"]
    assert stale.json()["detail"] == {
        "code": "run_data_revision_mismatch",
        "current_data_revision": new_pins["rev"],
        "current_catalog_fingerprint": new_pins["catalog"],
    }
    after = client.get(data_url, params=new_pins, headers=headers)
    assert after.status_code == 200, after.text
    assert after.headers["Cache-Control"] == "private, max-age=31536000, immutable"
    assert [(row["variable_name"], row["values"]) for row in after.json()["variables"]] == [
        ("ph", [6.8, 6.9])
    ]
    assert after.json()["eligibility_exclusions"] == []

    compared = compare(new_pins)
    assert compared.status_code == 200, compared.text
    comparison = compared.json()
    assert comparison["catalog_fingerprint"] == new_pins["catalog"]
    assert comparison["fingerprint"] != compared_before.json()["fingerprint"]
    assert [row["series_id"] for row in comparison["series"]] == [
        row["series_id"] for row in after.json()["variables"]
    ]
    stale_comparison = compare(old_pins)
    assert stale_comparison.status_code == 409, stale_comparison.text
    assert stale_comparison.json()["detail"]["current_catalog_fingerprint"] == new_pins["catalog"]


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
