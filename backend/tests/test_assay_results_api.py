"""Tests for offline assay result read API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4


from app.models.domain import AssayResult, Run, Sample
from tests.db_doubles import FakeLookupDB


def _assay_fixture():
    now = datetime.now(timezone.utc)
    run = SimpleNamespace(id=uuid4())
    sample = SimpleNamespace(id=uuid4(), run_id=run.id)
    result = SimpleNamespace(
        id=uuid4(),
        sample_id=sample.id,
        run_id=run.id,
        data_source_id=uuid4(),
        measurement_type_id=uuid4(),
        measurement_type_version=4,
        unit_id=uuid4(),
        canonical_unit_id=uuid4(),
        measurement_id=uuid4(),
        acquisition_id=None,
        acquisition_source_segment_id=None,
        observation_origin=None,
        value_numeric=3140.0,
        canonical_value_numeric=3.14,
        value_text=None,
        value_json=None,
        method="HPLC",
        preparation="filtered supernatant",
        dilution_factor=5.0,
        quality="good",
        validation_flags=[
            {
                "rule": "in_range",
                "severity": "info",
                "message": "Value is in range",
                "params": {},
            }
        ],
        result_metadata={"instrument": "hplc-01"},
        created_at=now,
        updated_at=now,
    )
    metric = SimpleNamespace(
        id=result.measurement_type_id,
        code="glucose",
        name="Glucose concentration",
    )
    unit = SimpleNamespace(id=result.unit_id, symbol="mg/L")
    canonical_unit = SimpleNamespace(id=result.canonical_unit_id, symbol="g/L")
    return run, sample, result, metric, unit, canonical_unit


def test_list_run_assay_results_returns_metric_and_lineage_fields(api_client, principal_factory):
    run, sample, result, metric, unit, canonical_unit = _assay_fixture()
    db = FakeLookupDB([(result, metric, unit, canonical_unit)], gets={Run: [run], Sample: [sample]})
    client = api_client(principal=principal_factory(), db=db)
    response = client.get(
        f"/api/runs/{run.id}/assay-results",
        params={"metric_code": "glucose", "quality": "good"},
    )

    assert response.status_code == 200
    body = response.json()
    assay_result = body["assay_results"][0]
    assert body["total"] == 1
    assert assay_result["sample_id"] == str(sample.id)
    assert assay_result["metric_code"] == "glucose"
    assert assay_result["metric_display_name"] == "Glucose concentration"
    assert assay_result["measurement_type_version"] == 4
    assert assay_result["unit_symbol"] == "mg/L"
    assert assay_result["value_numeric"] == 3140.0
    assert assay_result["canonical_unit_symbol"] == "g/L"
    assert assay_result["canonical_value_numeric"] == 3.14
    assert assay_result["measurement_id"] == str(result.measurement_id)
    assert assay_result["metadata"] == {"instrument": "hplc-01"}


def test_a_text_valued_result_is_not_reported_as_unconvertible(api_client, principal_factory):
    run, sample, result, metric, unit, _ = _assay_fixture()
    result.value_numeric = None
    result.canonical_value_numeric = None
    result.canonical_unit_id = None
    result.value_text = "below detection limit"
    metric.default_unit_id = uuid4()
    db = FakeLookupDB([(result, metric, unit, None)], gets={Run: [run], Sample: [sample]})
    client = api_client(principal=principal_factory(), db=db)
    response = client.get(f"/api/runs/{run.id}/assay-results")

    assert response.status_code == 200
    assert response.json()["assay_results"][0]["canonical_status"] == "no_value"


def test_list_run_assay_results_cursor_returns_stable_next_id(api_client, principal_factory):
    run, sample, first, metric, unit, canonical_unit = _assay_fixture()
    second = SimpleNamespace(**{**vars(first), "id": uuid4()})
    db = FakeLookupDB(
        [(first, metric, unit, canonical_unit), (second, metric, unit, canonical_unit)],
        gets={Run: [run], Sample: [sample]},
    )
    client = api_client(principal=principal_factory(), db=db)
    response = client.get(
        f"/api/runs/{run.id}/assay-results",
        params={"cursor": "true", "limit": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert [result["id"] for result in body["assay_results"]] == [str(first.id)]
    assert body["total"] == 2
    assert body["has_more"] is True
    assert body["next_cursor"] == str(first.id)
    assert body["offset"] == 0


def test_list_sample_assay_results_uses_sample_scope(api_client, principal_factory):
    run, sample, result, metric, unit, canonical_unit = _assay_fixture()
    db = FakeLookupDB([(result, metric, unit, canonical_unit)], gets={Run: [run], Sample: [sample]})
    client = api_client(principal=principal_factory(), db=db)
    response = client.get(f"/api/samples/{sample.id}/assay-results")

    assert response.status_code == 200
    assert response.json()["assay_results"][0]["id"] == str(result.id)


def test_list_run_assay_results_rejects_invalid_quality_filter(api_client, principal_factory):
    run, sample, result, metric, unit, canonical_unit = _assay_fixture()
    db = FakeLookupDB([(result, metric, unit, canonical_unit)], gets={Run: [run], Sample: [sample]})
    client = api_client(principal=principal_factory(), db=db)
    response = client.get(
        f"/api/runs/{run.id}/assay-results",
        params={"quality": "legacy_valid"},
    )

    assert response.status_code == 422
    assert "good, suspect, bad" in response.json()["detail"]


def test_assay_result_model_import_is_available():
    assert AssayResult.__tablename__ == "assay_results"
