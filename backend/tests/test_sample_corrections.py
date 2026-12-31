"""Corrected sample and assay values stay effective across reads and source replay."""

import csv
import io
import zipfile
from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import AuditLog, Run, Sample
from app.services.balance.run_facts import sample_withdrawals
from app.services.ingestion_pipeline import AssayRowResolutionError
from tests.factories.users import commit_user, session_authorization
from tests.test_curation_reprocess import _replace_stored_source
from tests.unit_resolution_support import (
    create_run,
    ingest,
    ingest_session,
    keyed,
    prepare_ingest_env,
    run_ingestion_worker,
    upload,
)
from tests.value_fidelity_oracle import decode_assay_groups

pytestmark = pytest.mark.integration
ASSAY_HEADER = "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n"


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def test_manual_glucose_quality_flags_and_correction(client, headers):
    run_id = create_run("manual assay quality")
    results_path = f"/api/runs/{run_id}/assay-results"
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={"sample_code": "S-1", "sample_time_hours": 8},
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]
    assay_ids = []
    for value in (-0.5, -0.03):
        created = client.post(
            f"/api/samples/{sample_id}/assay-results",
            headers=keyed(headers),
            json={
                "measurement_type_code": "glucose",
                "unit_symbol": "g/L",
                "value_numeric": value,
                "add_repeat": True,
            },
        )
        assert created.status_code == 201, created.text
        assay_ids.append(created.json()["result"]["id"])
    reply = client.get(results_path, headers=headers)
    assert reply.status_code == 200, reply.text
    readings = {row["id"]: row for row in reply.json()["assay_results"]}
    flagged, noise = (readings[result_id] for result_id in assay_ids)
    assert flagged["quality"] == "suspect"
    (flag,) = flagged["validation_flags"]
    assert (flag["rule"], flag["severity"]) == ("impossible", "warn")
    assert (noise["quality"], noise["validation_flags"]) == ("good", None)

    corrected = client.post(
        f"/api/assay-results/{flagged['id']}/corrections",
        headers=keyed(headers),
        json={"value_numeric": -0.02, "reason": "Checked the assay output"},
    )
    assert corrected.status_code == 200, corrected.text
    reply = client.get(results_path, headers=headers, params={"result_id": flagged["id"]})
    assert reply.status_code == 200, reply.text
    (result,) = reply.json()["assay_results"]
    assert (result["value_numeric"], result["quality"], result["validation_flags"]) == (
        -0.02,
        "good",
        None,
    )


@pytest.mark.parametrize(
    ("unit_symbol", "value", "bounds", "change", "rule"),
    [
        ("g/L", 150, {"validation_max": 200}, {"validation_max": 100}, "above_range"),
        ("g/L", 150, {"validation_min": 100}, {"validation_min": 200}, "below_range"),
        ("mg/L", 150_000, {"validation_max": 200}, {"default_unit_id": None}, "above_range"),
    ],
    ids=["upper-bound", "lower-bound", "default-unit"],
)
def test_metric_revision_refreshes_assay_range_flags(
    client, headers, unit_symbol, value, bounds, change, rule
):
    admin = commit_user("assay-range-admin@example.test", platform_roles=("admin",))
    admin_headers = {"Authorization": session_authorization(admin)}
    metric_path = "/api/metrics/glucose"
    initial = client.put(metric_path, headers=admin_headers, json=bounds)
    assert initial.status_code == 200, initial.text
    rules_path = f"/api/metric-types/{initial.json()['id']}/quality-rules"
    cleared = client.put(rules_path, headers=admin_headers, json={"quality_rules": []})
    assert cleared.status_code == 200, cleared.text

    run_id = create_run("assay range revision")
    sample = client.post(
        f"/api/runs/{run_id}/samples",
        headers=keyed(headers),
        json={"sample_code": "S-1", "sample_time_hours": 8},
    )
    assert sample.status_code == 201, sample.text
    sample_id = sample.json()["result"]["id"]
    assay = client.post(
        f"/api/samples/{sample_id}/assay-results",
        headers=keyed(headers),
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": unit_symbol,
            "value_numeric": value,
        },
    )
    assert assay.status_code == 201, assay.text
    result_id = assay.json()["result"]["id"]

    def read_assay():
        reply = client.get(
            f"/api/runs/{run_id}/assay-results", headers=headers, params={"result_id": result_id}
        )
        assert reply.status_code == 200, reply.text
        (result,) = reply.json()["assay_results"]
        return result

    result = read_assay()
    assert (result["quality"], result["validation_flags"]) == ("good", None)

    revised = client.put(metric_path, headers=admin_headers, json=change)
    assert revised.status_code == 200, revised.text
    result = read_assay()
    assert result["quality"] == "suspect"
    (flag,) = result["validation_flags"]
    assert (flag["rule"], flag["severity"]) == (rule, "warn")

    restored = client.put(
        metric_path, headers=admin_headers, json={field: initial.json()[field] for field in change}
    )
    assert restored.status_code == 200, restored.text
    result = read_assay()
    assert (result["quality"], result["validation_flags"]) == ("good", None)


def test_corrections_survive_source_reprocess_on_the_same_observations(client, headers):
    run_id = create_run("corrected imported sample")
    base = f"/api/runs/{run_id}"
    ingested = ingest(
        client,
        headers["Authorization"],
        "assay.csv",
        ASSAY_HEADER + "S-1,8,100,glucose,4200,mg/L\n",
        run_id,
        file_kind="assay",
    )
    assert ingested["status"] == "completed"
    (sample,) = client.get(f"{base}/samples", headers=headers).json()["samples"]
    (assay,) = client.get(f"{base}/assay-results", headers=headers).json()["assay_results"]
    sample_path = f"/api/samples/{sample['id']}/corrections"
    assay_path = f"/api/assay-results/{assay['id']}/corrections"
    with SessionLocal() as db:
        before = db.query(Run).filter_by(id=UUID(run_id)).one().data_revision

    key = keyed(headers)
    sample_body = {"sample_time_hours": 9, "volume_ml": 125, "reason": "Checked collection log"}
    corrected = client.post(sample_path, headers=key, json=sample_body)
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["result"]["data_revision"] == str(before + 1)
    replay = client.post(sample_path, headers=key, json=sample_body)
    assert replay.headers["Command-Replayed"] == "true"
    assert replay.json()["receipt_id"] == corrected.json()["receipt_id"]

    for offset, value, reason in [(2, 5000, "Reviewed output"), (3, 5500, "Checked dilution")]:
        corrected = client.post(
            assay_path, headers=keyed(headers), json={"value_numeric": value, "reason": reason}
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["result"]["data_revision"] == str(before + offset)

    _replace_stored_source(
        ingested["data_source_id"], ASSAY_HEADER + "S-1,8,100,glucose,5500,mg/L\n", "assay.csv"
    )
    replayed_source = client.post(
        f"/api/ingestions/{ingested['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert replayed_source.status_code == 202, replayed_source.text
    run_ingestion_worker()

    (current,) = client.get(f"{base}/samples", headers=headers).json()["samples"]
    assert (current["id"], current["sample_time_hours"], current["volume_ml"]) == (
        sample["id"],
        9,
        125,
    )
    (current_assay,) = client.get(f"{base}/assay-results", headers=headers).json()["assay_results"]
    assert (
        current_assay["id"],
        current_assay["value_numeric"],
        current_assay["canonical_value_numeric"],
    ) == (assay["id"], 5500, 5.5)
    data = client.get(
        f"{base}/data",
        headers=headers,
        params={"metrics": ["glucose"], "series_representation": "acquisition-v2"},
    )
    assert data.status_code == 200, data.text
    (chart_assay,) = decode_assay_groups(data.json()["assay_results"])
    (chart_sample,) = data.json()["samples"]
    assert chart_assay["canonical_value_numeric"] == 5.5
    assert chart_sample["sample_time_hours"] == 9

    exported = client.get(f"{base}/export?include=assays", headers=headers)
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        (row,) = csv.DictReader(io.StringIO(archive.read("assays.csv").decode()))
        assert (row["value"], row["reported_value"]) == ("5.5", "5500.0")

    sample_history = client.get(sample_path, headers=headers).json()
    assert sample_history["observation_id"] == sample["id"]
    (sample_edit,) = sample_history["corrections"]
    assert (sample_edit["before"]["sample_time_hours"], sample_edit["before"]["volume_ml"]) == (
        8,
        100,
    )
    assert sample_edit["reason"] == "Checked collection log"
    assert sample_edit["data_revision"] == str(before + 1)
    assert sample_edit["actor"] and sample_edit["corrected_at"]
    assay_history = client.get(assay_path, headers=headers).json()
    assert assay_history["observation_id"] == assay["id"]
    edits = assay_history["corrections"]
    assert [
        (edit["before"]["value_numeric"], edit["after"]["value_numeric"], edit["reason"])
        for edit in edits
    ] == [(4200, 5000, "Reviewed output"), (5000, 5500, "Checked dilution")]

    with SessionLocal() as db:
        assert db.query(Run).filter_by(id=UUID(run_id)).one().data_revision == before + 4
        samples = db.query(Sample).filter(Sample.run_id == run_id).all()
        assert sample_withdrawals(samples, has_sampled_volume=False).withdrawals == ((9, 0.125),)


@pytest.mark.parametrize("omit", [False, True], ids=["conflict", "omission"])
def test_replacement_reconciles_corrected_assay_results(client, headers, omit):
    run_id = create_run("replace corrected assay")
    assays = f"/api/runs/{run_id}/assay-results"
    retained = "S-2,9,100,glucose,3,g/L\n"
    recorded = "S-1,8,100,glucose,4,g/L\n"
    ingested = ingest(
        client,
        headers["Authorization"],
        "assay.csv",
        ASSAY_HEADER + recorded + retained,
        run_id,
        file_kind="assay",
    )
    source_id = ingested["data_source_id"]
    rows = client.get(assays, headers=headers).json()["assay_results"]
    result_id = next(row["id"] for row in rows if row["value_numeric"] == 4)
    path = f"/api/assay-results/{result_id}/corrections"
    corrected = client.post(
        path, headers=keyed(headers), json={"value_numeric": 5, "reason": "Reviewed instrument"}
    )
    assert corrected.status_code == 200, corrected.text
    replacement = ASSAY_HEADER + ("" if omit else recorded) + retained
    _replace_stored_source(source_id, replacement, "assay.csv")
    job = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed(headers),
    )
    assert job.status_code == 202, job.text
    if omit:
        run_ingestion_worker()
        (row,) = client.get(assays, headers=headers).json()["assay_results"]
        assert row["value_numeric"] == 3
        assert client.get(path, headers=headers).status_code == 404
        with SessionLocal() as db:
            audit = (
                db.query(AuditLog)
                .filter_by(action="delete", target_type="assay_result", target_id=result_id)
                .one()
            )
            assert audit.before_json is not None
            (edit,) = audit.before_json["correction_history"]
            assert (
                edit["before"]["value_numeric"],
                edit["after"]["value_numeric"],
                edit["reason"],
            ) == (4, 5, "Reviewed instrument")
    else:
        with pytest.raises(AssayRowResolutionError) as refused:
            run_ingestion_worker()
        assert refused.value.code == "assay_corrected_result_conflict"
        detail = client.get(f"/api/ingestions/{job.json()['id']}", headers=headers).json()
        assert "S-1" in detail["safe_error_message"]
        assert "Correct result" in detail["safe_error_message"]
        rows = client.get(assays, headers=headers).json()["assay_results"]
        assert next(row["value_numeric"] for row in rows if row["id"] == result_id) == 5


def test_an_hours_only_correction_stays_anchored_when_the_run_origin_moves(client, headers):
    run_id = create_run("corrected collection instant")
    run_path = f"/api/runs/{run_id}"
    first_origin = client.patch(
        run_path,
        headers=keyed(headers),
        json={"origin_ts_utc": "2025-01-01T00:00:00Z", "change_reason": "correction"},
    )
    assert first_origin.status_code == 200, first_origin.text
    created = client.post(
        f"{run_path}/samples",
        headers=keyed(headers),
        json={"sample_code": "S-1", "sample_ts_utc": "2025-01-01T08:00:00Z"},
    )
    assert created.status_code == 201, created.text
    path = f"/api/samples/{created.json()['result']['id']}"
    corrected = client.post(
        f"{path}/corrections",
        headers=keyed(headers),
        json={"sample_time_hours": 9, "reason": "Checked collection time"},
    )
    assert corrected.status_code == 200, corrected.text
    moved = client.patch(
        run_path,
        headers=keyed(headers),
        json={"origin_ts_utc": "2025-01-01T01:00:00Z", "change_reason": "correction"},
    )
    assert moved.status_code == 200, moved.text
    sample = client.get(path, headers=headers).json()
    assert (sample["sample_time_hours"], sample["sample_ts_utc"]) == (8, "2025-01-01T09:00:00Z")


CORRECTED_KINDS = ["sample", "assay_result"]


def test_identical_correction_returns_the_current_revision_without_history(client, headers):
    for kind in CORRECTED_KINDS:
        run_id = create_run("identical correction")
        sample = client.post(
            f"/api/runs/{run_id}/samples",
            headers=keyed(headers),
            json={"sample_code": "S-1", "sample_time_hours": 8, "volume_ml": 100},
        )
        assert sample.status_code == 201, sample.text
        path = f"/api/samples/{sample.json()['result']['id']}"
        body = {"sample_time_hours": 8, "volume_ml": 100, "reason": "Checked collection log"}
        created = sample
        if kind == "assay_result":
            created = client.post(
                f"{path}/assay-results",
                headers=keyed(headers),
                json={"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 3},
            )
            assert created.status_code == 201, created.text
            path = f"/api/assay-results/{created.json()['result']['id']}"
            body = {"value_numeric": 3, "reason": "Checked output"}
        corrected = client.post(f"{path}/corrections", headers=keyed(headers), json=body)
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["result"] == created.json()["result"]
        assert client.get(f"{path}/corrections", headers=headers).json() == {
            "observation_id": created.json()["result"]["id"],
            "corrections": [],
        }


def test_sample_correction_requires_a_scientist_and_valid_fields(client, headers, monkeypatch):
    run_id = create_run("sample correction validation")
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8},
        headers=keyed(headers),
    )
    assert created.status_code == 201, created.text
    path = f"/api/samples/{created.json()['result']['id']}/corrections"
    for body in (
        {"volume_ml": 10, "reason": "  "},
        {"volume_ml": 0, "reason": "Checked volume"},
        {"reason": "Missing correction"},
    ):
        response = client.post(path, headers=keyed(headers), json=body)
        assert response.status_code == 422, response.text

    technician = ingest_session("technician")
    response = client.post(
        path,
        headers=keyed({"Authorization": technician}),
        json={"volume_ml": 10, "reason": "Checked volume"},
    )
    assert response.status_code == 403, response.text
    assert client.get(path, headers={"Authorization": technician}).json() == {
        "observation_id": created.json()["result"]["id"],
        "corrections": [],
    }
    with SessionLocal() as db:
        assert db.query(Run).filter_by(id=UUID(run_id)).one().data_revision == 1


def test_correcting_a_conflicting_sample_allows_the_failed_import_to_retry(client, headers):
    run_id = create_run("sample conflict correction")
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 8, "volume_ml": 100},
        headers=keyed(headers),
    )
    assert created.status_code == 201, created.text
    sample_id = created.json()["result"]["id"]
    accepted = upload(
        client,
        headers["Authorization"],
        "conflicting-assay.csv",
        "sample_code,sample_time_hours,sample_volume_ml,analyte,value,unit\n"
        "S-1,8,125,glucose,4.2,g/L\n",
        run_id,
        file_kind="assay",
    )
    assert accepted.status_code == 202, accepted.text
    job_path = f"/api/ingestions/{accepted.json()['job_id']}"
    with pytest.raises(AssayRowResolutionError):
        run_ingestion_worker()
    failure = client.get(job_path, headers=headers).json()
    assert failure["error_code"] == "assay_sample_metadata_conflict"
    assert "Correct sample" in failure["safe_error_message"]

    corrected = client.post(
        f"/api/samples/{sample_id}/corrections",
        json={"volume_ml": 120, "reason": "Measured actual withdrawal"},
        headers=keyed(headers),
    )
    assert corrected.status_code == 200, corrected.text
    retry = client.post(f"{job_path}/retry", headers=keyed(headers))
    assert retry.status_code == 202, retry.text
    run_ingestion_worker()
    assert client.get(job_path, headers=headers).json()["status"] == "completed"
    (sample,) = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    assert (sample["id"], sample["volume_ml"]) == (sample_id, 120)
