"""Time-series unit resolution through the real upload and worker path (#634)."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import Unit
from tests.unit_resolution_support import (
    GREEK_MU,
    MICRO_SIGN,
    create_run,
    curated_codes,
    ingest,
    prepare_ingest_env,
    mapping_for,
    normalized_rows,
)


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


@pytest.mark.integration
def test_unresolved_unit_symbol_is_kept_out_of_the_curated_rows(ingest_env, client):
    run_id = create_run("unresolved-unit-run")
    detail = ingest(
        client,
        ingest_env,
        "unresolved.csv",
        "Time (h),Glucose (grams/L),OD 600\n0,13.0,0.10\n2,15.0,0.25\n",
        run_id,
    )

    mapping = mapping_for(run_id, "Glucose (grams/L)")
    assert mapping.unit_resolution == "explicit_unresolved"
    assert mapping.unit_id is None
    assert mapping.unit_symbol_raw == "grams/L"

    rows = normalized_rows(run_id, "Glucose (grams/L)")
    assert [row.unit_resolution for row in rows] == ["explicit_unresolved"] * 2
    assert all(row.unit_id is None for row in rows)
    assert all(row.original_unit_id is None for row in rows)
    assert all(row.quality == "suspect" for row in rows)
    assert [row.value_numeric for row in rows] == [13.0, 15.0]
    assert rows[0].norm_metadata["source_unit_symbol"] == "grams/L"

    assert "glucose" not in curated_codes(run_id)
    assert detail["step_details"]["normalize"]["unresolved_units"] == {
        "row_count": 2,
        "columns": [
            {"column_name": "Glucose (grams/L)", "unit_symbol": "grams/L", "row_count": 2}
        ],
    }
    assert any("unit symbol matched no unit" in w for w in detail["result"]["warnings"])

    data = client.get(
        f"/api/runs/{run_id}/data",
        headers={"X-Api-Key": ingest_env},
    ).json()
    warning = next(w for w in data["warnings"] if w["code"] == "unit_unresolved")
    assert warning["count"] == 2
    assert warning["detail"] == [
        {"column_name": "Glucose (grams/L)", "unit_symbol": "grams/L", "row_count": 2}
    ]

@pytest.mark.integration
def test_capitalization_is_not_folded_into_a_match(ingest_env, client):
    lower_run = create_run("lowercase-unit-run")
    ingest(
        client,
        ingest_env,
        "lower.csv",
        "Time (h),Agitation (rpm)\n0,150\n",
        lower_run,
    )
    upper_run = create_run("uppercase-unit-run")
    ingest(
        client,
        ingest_env,
        "upper.csv",
        "Time (h),Agitation (RPM)\n0,150\n",
        upper_run,
    )

    assert mapping_for(lower_run, "Agitation (rpm)").unit_resolution == "explicit_unresolved"
    upper = mapping_for(upper_run, "Agitation (RPM)")
    assert upper.unit_resolution == "resolved"
    with SessionLocal() as db:
        assert db.get(Unit, upper.unit_id).symbol == "RPM"

@pytest.mark.integration
def test_both_micro_code_points_resolve_to_one_unit(ingest_env, client):
    sign_run = create_run("micro-sign-run")
    ingest(
        client,
        ingest_env,
        "micro-sign.csv",
        f"Time (h),Glucose ({MICRO_SIGN}g/L)\n0,1000000\n",
        sign_run,
    )
    mu_run = create_run("greek-mu-run")
    ingest(
        client,
        ingest_env,
        "greek-mu.csv",
        f"Time (h),Glucose ({GREEK_MU}g/L)\n0,1000000\n",
        mu_run,
    )

    sign_mapping = mapping_for(sign_run, f"Glucose ({MICRO_SIGN}g/L)")
    mu_mapping = mapping_for(mu_run, f"Glucose ({GREEK_MU}g/L)")
    assert sign_mapping.unit_resolution == "resolved"
    assert sign_mapping.unit_id == mu_mapping.unit_id
    assert normalized_rows(sign_run, f"Glucose ({MICRO_SIGN}g/L)")[0].value_numeric == 1.0

@pytest.mark.integration
def test_an_absent_unit_records_the_default_it_adopted(ingest_env, client):
    run_id = create_run("absent-unit-run")
    ingest(
        client,
        ingest_env,
        "absent.csv",
        "Time (h),Glucose,OD 600\n0,13.0,0.10\n",
        run_id,
    )

    glucose = mapping_for(run_id, "Glucose")
    assert glucose.unit_resolution == "absent_default"
    assert glucose.unit_symbol_raw is None
    with SessionLocal() as db:
        assert db.get(Unit, glucose.unit_id).symbol == "g/L"

    glucose_row = normalized_rows(run_id, "Glucose")[0]
    assert glucose_row.unit_resolution == "absent_default"
    assert glucose_row.original_unit_id is None
    assert glucose_row.norm_metadata == {"unit_assumption": "metric_default"}
    assert glucose_row.quality == "good"

    od_mapping = mapping_for(run_id, "OD 600")
    assert od_mapping.unit_resolution == "absent"
    assert od_mapping.unit_id is None
    od_row = normalized_rows(run_id, "OD 600")[0]
    assert od_row.unit_resolution == "absent"
    assert od_row.unit_id is None
    assert od_row.norm_metadata is None

@pytest.mark.integration
def test_a_known_unit_of_another_dimension_is_never_converted(ingest_env, client):
    run_id = create_run("incompatible-unit-run")
    ingest(
        client,
        ingest_env,
        "incompatible.csv",
        "Time (h),Glucose (RPM)\n0,150\n",
        run_id,
    )

    mapping = mapping_for(run_id, "Glucose (RPM)")
    assert mapping.unit_resolution == "resolved"

    row = normalized_rows(run_id, "Glucose (RPM)")[0]
    assert row.unit_resolution == "resolved"
    assert row.value_numeric == 150.0
    assert row.unit_id == mapping.unit_id
    assert row.original_unit_id == mapping.unit_id
    assert row.quality == "suspect"
    assert row.norm_metadata["unit_normalized"] is False
    assert "conversion_rule" not in row.norm_metadata

@pytest.mark.integration
def test_a_converted_row_records_the_rule_that_converted_it(ingest_env, client):
    run_id = create_run("converted-unit-run")
    ingest(
        client,
        ingest_env,
        "converted.csv",
        "Time (h),Glucose (mg/L)\n0,1000\n",
        run_id,
    )

    row = normalized_rows(run_id, "Glucose (mg/L)")[0]
    assert row.value_numeric == 1.0
    assert row.original_value == 1000.0
    assert row.quality == "good"
    assert row.norm_metadata["conversion_rule"] == "mg/L[1/1000,0]>g/L|g/L"
    with SessionLocal() as db:
        assert db.get(Unit, row.original_unit_id).symbol == "mg/L"
        assert db.get(Unit, row.unit_id).symbol == "g/L"
