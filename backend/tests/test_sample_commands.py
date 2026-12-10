"""Sample and assay writers under the scoped command runner: keys, receipts, refusals and rows."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import (
    AssayResult,
    AuditLog,
    CommandReceipt,
    MeasurementType,
    Run,
    Sample,
    Workspace,
)
from app.services import sample_commands, sample_writes
from tests.database_synchronization import wait_for_lock_waiters
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def _receipts(operation: str) -> int:
    with SessionLocal() as db:
        return db.query(CommandReceipt).filter(CommandReceipt.operation == operation).count()


def _revision(run_id: str) -> int:
    with SessionLocal() as db:
        return db.get_one(Run, UUID(run_id)).data_revision


def _rows(model, run_id: str) -> int:
    with SessionLocal() as db:
        return db.query(model).filter(model.run_id == UUID(run_id)).count()


def _audits(target_type: str, workspace_id) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.workspace_id == workspace_id, AuditLog.target_type == target_type)
            .all()
        )


def _sample(client, headers, run_id: str, code: str = "S-1", **fields) -> str:
    created = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": code, "sample_time_hours": 8, **fields},
        headers=keyed(headers),
    )
    assert created.status_code == 201, created.text
    return created.json()["result"]["id"]


def test_sample_create_answers_a_receipt_that_replays_and_refuses_a_reused_key(client, headers):
    run_id = create_run("manual sample")
    key = keyed(headers)
    body = {
        "sample_code": "S-1",
        "sample_name": "Feed",
        "sample_time_hours": 8,
        "phase_label": "feed",
    }
    before = _receipts("sample.create")

    first = client.post(f"/api/runs/{run_id}/samples", json=body, headers=key)
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert receipt["operation"] == "sample.create"
    assert receipt["result"]["kind"] == "sample"
    assert receipt["result"]["data_revision"] == "1"
    assert first.headers[RECEIPT_ID_HEADER] == receipt["receipt_id"]
    assert REPLAYED_HEADER not in first.headers
    sample = client.get(f"/api/samples/{receipt['result']['id']}", headers=headers).json()
    assert {k: sample[k] for k in body} == body
    assert sample["time_source"] == "manual"

    replay = client.post(
        f"/api/runs/{run_id}/samples", json={**body, "time_source": "manual"}, headers=key
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["receipt_id"] == receipt["receipt_id"]
    assert replay.headers[REPLAYED_HEADER] == "true"

    reused = client.post(
        f"/api/runs/{run_id}/samples", json={**body, "sample_code": "S-2"}, headers=key
    )
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"

    assert _rows(Sample, run_id) == 1
    assert _receipts("sample.create") == before + 1
    assert _revision(run_id) == 1
    with SessionLocal() as db:
        workspace_id = db.get_one(Run, UUID(run_id)).workspace_id
    (audit,) = [row for row in _audits("sample", workspace_id) if row.target_id == sample["id"]]
    assert audit.after_json["sample_code"] == "S-1"


def test_a_duplicate_sample_code_is_refused_and_writes_nothing(client, headers):
    run_id = create_run("duplicate code")
    _sample(client, headers, run_id)
    before = _receipts("sample.create")

    duplicate = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 9},
        headers=keyed(headers),
    )

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"] == {
        "code": "sample_code_exists",
        "message": "Sample code 'S-1' already exists for this run",
        "sample_code": "S-1",
    }
    assert _rows(Sample, run_id) == 1
    assert _receipts("sample.create") == before
    assert _revision(run_id) == 1


def test_a_write_without_a_key_changes_nothing(client, headers):
    run_id = create_run("keyless sample")

    response = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-1", "sample_time_hours": 1},
        headers=headers,
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "idempotency_key_required"
    assert _rows(Sample, run_id) == 0


def test_assay_create_stores_the_canonical_value_and_bumps_the_revision(client, headers):
    run_id = create_run("manual assay")
    sample_id = _sample(client, headers, run_id)
    path = f"/api/samples/{sample_id}/assay-results"
    key = keyed(headers)
    body = {
        "measurement_type_code": "glucose",
        "unit_symbol": "mg/L",
        "value_numeric": 1000,
        "method": "HPLC",
        "dilution_factor": 5,
        "note": "diluted",
        "metadata": {"instrument": "hplc-01"},
    }

    created = client.post(path, json=body, headers=key)

    assert created.status_code == 201, created.text
    receipt = created.json()
    assert receipt["operation"] == "assay_result.create"
    assert receipt["result"]["kind"] == "assay_result"
    assert receipt["result"]["data_revision"] == "2"
    replay = client.post(path, json={**body, "quality": "good"}, headers=key)
    assert replay.status_code == 201, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"
    (row,) = client.get(path, headers=headers).json()["assay_results"]
    assert row["id"] == receipt["result"]["id"]
    assert (row["value_numeric"], row["unit_symbol"]) == (1000, "mg/L")
    assert (row["canonical_value_numeric"], row["canonical_unit_symbol"]) == (1.0, "g/L")
    assert (row["method"], row["dilution_factor"]) == ("HPLC", 5)
    assert {key: row["metadata"][key] for key in ("instrument", "note")} == {
        "instrument": "hplc-01",
        "note": "diluted",
    }
    assert row["observation_origin"]["kind"] == "manual_entry"
    assert _revision(run_id) == 2
    with SessionLocal() as db:
        workspace_id = db.get_one(Run, UUID(run_id)).workspace_id
    assert [row.target_id for row in _audits("assay_result", workspace_id)] == [
        receipt["result"]["id"]
    ]


@pytest.mark.parametrize(
    "first_method,second_method",
    [({"method": "\tHPLC "}, {"method": "hplc"}), ({"method": " \t "}, {})],
)
def test_probable_duplicate_assay_names_the_result_to_correct(
    client, headers, first_method, second_method
):
    run_id = create_run("duplicate assay")
    sample_id = _sample(client, headers, run_id)
    path = f"/api/samples/{sample_id}/assay-results"
    body = {"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1}
    first = client.post(path, json={**body, **first_method}, headers=keyed(headers))
    assert first.status_code == 201, first.text
    result_id = first.json()["result"]["id"]
    before = _receipts("assay_result.create")

    duplicate = client.post(
        path, json={**body, **second_method, "value_numeric": 2}, headers=keyed(headers)
    )

    assert duplicate.status_code == 409, duplicate.text
    detail = duplicate.json()["detail"]
    assert (detail["code"], detail["existing_result_id"]) == ("assay_result_exists", result_id)
    assert _receipts("assay_result.create") == before
    assert _rows(AssayResult, run_id) == 1
    assert _revision(run_id) == 2

    different_method = client.post(
        path, json={**body, "method": "enzymatic"}, headers=keyed(headers)
    )
    assert different_method.status_code == 201, different_method.text
    assert _rows(AssayResult, run_id) == 2
    existing = client.get(
        f"/api/runs/{run_id}/assay-results", params={"result_id": result_id}, headers=headers
    )
    assert existing.status_code == 200, existing.text
    (row,) = existing.json()["assay_results"]
    assert (row["id"], row["value_numeric"]) == (result_id, 1)


def test_two_overlapping_assay_submissions_leave_one_result(client, headers):
    run_id = create_run("overlapping assays")
    sample_id = _sample(client, headers, run_id)
    path = f"/api/samples/{sample_id}/assay-results"
    body = {"measurement_type_code": "glucose", "unit_symbol": "g/L", "method": "HPLC"}
    before = _receipts("assay_result.create")

    def submit(value):
        return client.post(path, json={**body, "value_numeric": value}, headers=keyed(headers))

    with SessionLocal() as blocker, ThreadPoolExecutor(max_workers=2) as pool:
        blocker.execute(select(Run.id).where(Run.id == UUID(run_id)).with_for_update())
        pending = [pool.submit(submit, value) for value in (1, 2)]
        wait_for_lock_waiters(blocker, minimum_waiters=2)
        blocker.commit()
        first, second = sorted(
            (future.result(timeout=30) for future in pending), key=lambda r: r.status_code
        )

    assert (first.status_code, second.status_code) == (201, 409), (first.text, second.text)
    result_id = first.json()["result"]["id"]
    assert second.json()["detail"]["existing_result_id"] == result_id
    (row,) = client.get(path, headers=headers).json()["assay_results"]
    assert row["id"] == result_id
    assert _receipts("assay_result.create") == before + 1
    assert _revision(run_id) == 2


def test_imported_assay_does_not_block_a_manual_result(client, headers):
    run_id = create_run("imported and manual assays")
    imported = ingest(
        client,
        headers["Authorization"],
        "assay.csv",
        "sample_code,sample_time_hours,analyte,value,unit,method\nS-1,8,glucose,1,g/L,HPLC\n",
        run_id,
        file_kind="assay",
    )
    assert imported["status"] == "completed"
    (sample,) = client.get(f"/api/runs/{run_id}/samples", headers=headers).json()["samples"]
    path = f"/api/samples/{sample['id']}/assay-results"

    created = client.post(
        path,
        json={
            "measurement_type_code": "glucose",
            "unit_symbol": "g/L",
            "value_numeric": 2,
            "method": "HPLC",
        },
        headers=keyed(headers),
    )

    assert created.status_code == 201, created.text
    rows = client.get(path, headers=headers).json()["assay_results"]
    assert sorted((row["value_numeric"], row["method"]) for row in rows) == [
        (1, "HPLC"),
        (2, "HPLC"),
    ]


def test_an_assay_result_records_the_metric_version_current_at_the_write(client, headers):
    run_id = create_run("manual assay version")
    sample_id = _sample(client, headers, run_id)
    path = f"/api/samples/{sample_id}/assay-results"
    with SessionLocal() as db:
        current = db.scalar(
            select(MeasurementType.current_version).where(MeasurementType.code == "glucose")
        )

    created = client.post(
        path,
        json={
            "measurement_type_code": "glucose",
            "measurement_type_version": 999,
            "unit_symbol": "g/L",
            "value_numeric": 1,
        },
        headers=keyed(headers),
    )

    assert created.status_code == 201, created.text
    (row,) = client.get(path, headers=headers).json()["assay_results"]
    assert row["measurement_type_version"] == current


@pytest.mark.parametrize(
    "body,status,detail",
    [
        (
            {"measurement_type_code": "nothing", "unit_symbol": "g/L", "value_numeric": 1},
            422,
            {
                "code": "unknown_metric",
                "message": "Unknown measurement type code: nothing",
                "metric": "nothing",
            },
        ),
        (
            {"measurement_type_code": "glucose", "unit_symbol": "furlong", "value_numeric": 1},
            422,
            {"code": "unknown_unit", "unit": "furlong"},
        ),
        (
            {"measurement_type_code": "glucose", "unit_symbol": "RPM", "value_numeric": 1},
            422,
            {"code": "assay_unit_incompatible", "canonical_unit": "g/L"},
        ),
    ],
)
def test_assay_refusals_write_nothing(client, headers, body, status, detail):
    run_id = create_run("refused assay")
    sample_id = _sample(client, headers, run_id)
    before = _receipts("assay_result.create")

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results", json=body, headers=keyed(headers)
    )

    assert refused.status_code == status, refused.text
    answered = refused.json()["detail"]
    assert {key: answered[key] for key in detail} == detail
    assert _rows(AssayResult, run_id) == 0
    assert _receipts("assay_result.create") == before
    assert _revision(run_id) == 1


def test_an_assay_value_too_large_for_the_canonical_unit_is_refused(client, headers):
    adopt_default_units({"glucose": "mg/L"})
    run_id = create_run("overflowing assay")
    sample_id = _sample(client, headers, run_id)
    body = {"measurement_type_code": "glucose", "unit_symbol": "g/L", "value_numeric": 1e308}
    before = _receipts("assay_result.create")

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results", json=body, headers=keyed(headers)
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "non_finite_value",
        "message": "1e+308 g/L is too large to convert to mg/L",
        "unit": "g/L",
        "canonical_unit": "mg/L",
    }
    assert _rows(AssayResult, run_id) == 0
    assert _receipts("assay_result.create") == before
    assert _revision(run_id) == 1


def test_a_hidden_sample_is_not_found_before_its_body_is_read(client, headers):
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.flush()
        run = Run(workspace_id=other.id, name="hidden", status="completed", timezone="UTC")
        db.add(run)
        db.flush()
        sample = Sample(id=uuid4(), run_id=run.id, sample_code="S-1", sample_time_hours=1)
        db.add(sample)
        db.commit()
        hidden_id, run_id = sample.id, run.id
    body = {"measurement_type_code": "nothing", "unit_symbol": "g/L", "value_numeric": 1}

    hidden = client.post(
        f"/api/samples/{hidden_id}/assay-results", json=body, headers=keyed(headers)
    )
    unknown = client.post(
        f"/api/samples/{uuid4()}/assay-results", json=body, headers=keyed(headers)
    )
    hidden_run = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-2", "sample_time_hours": 1},
        headers=keyed(headers),
    )

    assert hidden.status_code == unknown.status_code == hidden_run.status_code == 404
    assert hidden.json() == unknown.json() == hidden_run.json() == {"detail": {"code": "not_found"}}
    assert _rows(AssayResult, str(run_id)) == 0
    assert _rows(Sample, str(run_id)) == 1


def test_a_catalogue_change_during_the_assay_write_is_refused_and_rolled_back(
    client, headers, monkeypatch
):
    run_id = create_run("catalogue race")
    sample_id = _sample(client, headers, run_id)
    original = sample_writes.record_assay_unit_evidence

    def concurrent_catalogue_write(*args, **kwargs):
        original(*args, **kwargs)
        with SessionLocal() as writer:
            writer.execute(text("UPDATE unit_aliases SET alias=alias WHERE false"))
            writer.commit()

    monkeypatch.setattr(sample_writes, "record_assay_unit_evidence", concurrent_catalogue_write)
    before = _receipts("assay_result.create")

    refused = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={"measurement_type_code": "glucose", "unit_symbol": "mg/L", "value_numeric": 1},
        headers=keyed(headers),
    )

    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": {"code": "scientific_catalogue_changed"}}
    assert refused.headers["Retry-After"] == "1"
    assert _rows(AssayResult, run_id) == 0
    assert _receipts("assay_result.create") == before
    assert _revision(run_id) == 1


def test_timestamp_samples_project_hours_only_when_the_run_has_an_origin(client, headers):
    run_id = create_run("origin projection")
    before_origin = _sample(
        client, headers, run_id, "T-1", sample_time_hours=None, sample_ts_utc="2025-01-01T02:00:00Z"
    )
    assert (
        client.get(f"/api/samples/{before_origin}", headers=headers).json()["sample_time_hours"]
        is None
    )

    with SessionLocal() as db:
        run = db.get_one(Run, UUID(run_id))
        run.origin_ts_utc = datetime(2025, 1, 1, tzinfo=timezone.utc)
        run.origin_kind = "declared"
        db.commit()

    after_origin = _sample(
        client, headers, run_id, "T-2", sample_time_hours=None, sample_ts_utc="2025-01-01T02:00:00Z"
    )
    assert (
        client.get(f"/api/samples/{after_origin}", headers=headers).json()["sample_time_hours"] == 2
    )


def test_a_change_to_the_reporting_species_during_resolution_returns_a_conflict(
    client,
    headers,
    monkeypatch,
):
    adopt_default_units({"ammonia_conc": "mM"})
    run_id = create_run("assay conversion catalog race")
    sample_id = _sample(client, headers, run_id)
    load = sample_commands.load_unit_resolver

    def change_basis(db):
        with SessionLocal() as writer:
            writer.execute(
                update(MeasurementType)
                .where(MeasurementType.code == "ammonia_conc")
                .values(reported_as="glutamine")
            )
            writer.commit()
        return load(db)

    monkeypatch.setattr(sample_commands, "load_unit_resolver", change_basis)
    before = _receipts("assay_result.create")
    refused = client.post(
        f"/api/samples/{sample_id}/assay-results",
        json={
            "measurement_type_code": "ammonia_conc",
            "unit_symbol": "mg/L",
            "value_numeric": 170.31,
        },
        headers=keyed(headers),
    )

    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": {"code": "scientific_catalogue_changed"}},
    )
    assert refused.headers["Retry-After"] == "1"
    assert _rows(AssayResult, run_id) == 0
    assert _receipts("assay_result.create") == before
    assert _revision(run_id) == 1


def test_an_unknown_assay_unit_lists_convertible_paired_units_only_with_a_valid_species(
    client,
    headers,
):
    adopt_default_units({"ammonia_conc": "mM", "product_concentration": "g/L"})
    sample_id = _sample(client, headers, create_run("accepted assay units"))
    accepted = {}
    for metric in ("ammonia_conc", "product_concentration"):
        response = client.post(
            f"/api/samples/{sample_id}/assay-results",
            json={"measurement_type_code": metric, "unit_symbol": "unknown", "value_numeric": 1},
            headers=keyed(headers),
        )
        assert (response.status_code, response.json()["detail"]["code"]) == (422, "unknown_unit")
        accepted[metric] = response.json()["detail"]["accepted_units"]

    assert {"mM", "g/L", "mg/L"} <= set(accepted["ammonia_conc"])
    assert "mM" not in accepted["product_concentration"]
    assert "C" not in accepted["ammonia_conc"]
