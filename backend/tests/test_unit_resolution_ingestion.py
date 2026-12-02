"""Time-series unit resolution through the real upload and worker path (#634)."""

from fractions import Fraction

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.workers.ingestion import IngestionWorker
from tests.channel_eligibility_fixtures import measurement_ineligibility_reason
from tests.unit_resolution_support import (
    GREEK_MU,
    MICRO_SIGN,
    adopt_default_units,
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    normalized_rows,
    prepare_ingest_env,
    upload,
)


@pytest.fixture
def ingest_env(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


@pytest.mark.integration
def test_a_header_unit_too_long_for_the_column_is_truncated(ingest_env, client):
    symbol = "grams-per-liter-" * 5
    header = f"Glucose ({symbol})"
    run_id = create_run("long-unit-run")
    detail = ingest(
        client,
        ingest_env,
        "long-unit.csv",
        f"Time (h),{header}\n0,13.0\n",
        run_id,
    )
    # `measurements_raw.unit_raw` is varchar(50) too, so an unclamped header fails the
    # whole job on the raw copy before a mapping is written at all.
    assert detail["status"] == "completed", detail

    mapping = mapping_for(run_id, header)
    assert mapping.unit_symbol_raw == symbol[:50]
    assert mapping.unit_resolution == "explicit_unresolved"
    assert mapping.unit_id is None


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
            {
                "column_name": "Glucose (grams/L)",
                "unit_symbol": "grams/L",
                "row_count": 2,
                "reason": "unresolved",
            }
        ],
    }
    assert any("unit symbol matched no unit" in w for w in detail["result"]["warnings"])
    # The uncurated-column warning must not overwrite the detected columns the job reports.
    assert detail["result"]["columns_detected"] == [
        "Time (h)",
        "Glucose (grams/L)",
        "OD 600",
    ]

    data = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
        headers={"X-Api-Key": ingest_env},
    ).json()
    warning = next(w for w in data["warnings"] if w["code"] == "unit_unresolved")
    assert warning["count"] == 2
    assert warning["detail"] == [
        {
            "column_name": "Glucose (grams/L)",
            "unit_symbol": "grams/L",
            "row_count": 2,
            "reason": "unresolved",
        }
    ]


@pytest.mark.integration
def test_capitalization_is_not_folded_into_a_match(ingest_env, client):
    mixed_run = create_run("mixed-case-unit-run")
    ingest(
        client,
        ingest_env,
        "mixed.csv",
        "Time (h),Agitation (Rpm)\n0,150\n",
        mixed_run,
    )
    upper_run = create_run("uppercase-unit-run")
    ingest(
        client,
        ingest_env,
        "upper.csv",
        "Time (h),Agitation (RPM)\n0,150\n",
        upper_run,
    )

    assert mapping_for(mixed_run, "Agitation (Rpm)").unit_resolution == "explicit_unresolved"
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
def test_bracketed_header_units_resolve_like_parenthesised_ones(ingest_env, client):
    run_id = create_run("bracket-unit-run")
    detail = ingest(
        client,
        ingest_env,
        "brackets.csv",
        "Time (h),pH [pH],OD600 [AU],Glucose [mg/L]\n0,6.8,0.10,1000\n",
        run_id,
    )
    assert detail["status"] == "completed", detail

    mappings = {
        header: mapping_for(run_id, header)
        for header in ("pH [pH]", "OD600 [AU]", "Glucose [mg/L]")
    }
    with SessionLocal() as db:
        resolved = {
            header: (
                db.get(MeasurementType, mapping.measurement_type_id).code,
                mapping.resolution_method,
                mapping.unit_symbol_raw,
            )
            for header, mapping in mappings.items()
        }
    assert resolved == {
        "pH [pH]": ("ph", "exact", "pH"),
        "OD600 [AU]": ("od_600", "exact", "AU"),
        "Glucose [mg/L]": ("glucose", "exact", "mg/L"),
    }
    glucose = normalized_rows(run_id, "Glucose [mg/L]")[0]
    assert (glucose.unit_resolution, glucose.value_numeric) == ("resolved", 1.0)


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
    assert glucose_row.norm_metadata["unit_assumption"] == "metric_default"
    assert glucose_row.quality == "good"

    od_mapping = mapping_for(run_id, "OD 600")
    assert od_mapping.unit_resolution == "absent"
    assert od_mapping.unit_id is None
    od_row = normalized_rows(run_id, "OD 600")[0]
    assert od_row.unit_resolution == "absent"
    assert od_row.unit_id is None
    assert od_row.norm_metadata["scientific_unit_evidence"]["unit_resolution"] == "absent"


@pytest.mark.integration
def test_a_known_unit_of_another_dimension_is_never_converted(ingest_env, client):
    run_id = create_run("incompatible-unit-run")
    detail = ingest(
        client,
        ingest_env,
        "incompatible.csv",
        "Time (h),Glucose (°C)\n0,150\n",
        run_id,
    )

    mapping = mapping_for(run_id, "Glucose (°C)")
    assert mapping.unit_resolution == "resolved"

    row = normalized_rows(run_id, "Glucose (°C)")[0]
    assert row.unit_resolution == "incompatible"
    assert row.value_numeric == 150.0
    assert row.unit_id == mapping.unit_id
    assert row.original_unit_id == mapping.unit_id
    assert row.quality == "suspect"
    assert row.norm_metadata["unit_normalized"] is False
    assert row.norm_metadata["code"] == "unit_incompatible"
    assert row.norm_metadata["source_unit_symbol"] == "C"
    assert "conversion_rule" not in row.norm_metadata

    assert "glucose" not in curated_codes(run_id)
    assert detail["step_details"]["normalize"]["unresolved_units"] == {
        "row_count": 1,
        "columns": [
            {
                "column_name": "Glucose (°C)",
                "unit_symbol": "°C",
                "row_count": 1,
                "reason": "incompatible",
            }
        ],
    }
    assert any("not on the metric's dimension" in w for w in detail["result"]["warnings"])

    data = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
        headers={"X-Api-Key": ingest_env},
    ).json()
    warning = next(w for w in data["warnings"] if w["code"] == "unit_unresolved")
    assert warning["detail"] == [
        {
            "column_name": "Glucose (°C)",
            "unit_symbol": "°C",
            "row_count": 1,
            "reason": "incompatible",
        }
    ]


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


@pytest.mark.integration
def test_a_reading_too_large_for_the_metric_unit_fails_the_job_naming_the_cell(ingest_env, client):
    adopt_default_units({"glucose": "mg/L"})
    run_id = create_run("overflowing-unit-run")
    csv = "Time (h),Glucose (g/L)\n0,1\n1,1e308\n"
    response = upload(client, ingest_env, "overflow.csv", csv, run_id)
    with SessionLocal() as db, pytest.raises(CodedIngestionInputError, match="to convert to mg/L"):
        IngestionWorker(db, heartbeat_session_factory=None).run_once()

    job_id = response.json()["job_id"]
    detail = client.get(f"/api/ingestions/{job_id}", headers={"X-Api-Key": ingest_env}).json()
    assert (detail["status"], detail["job_attempt"], detail["error_code"]) == (
        "dead_letter",
        1,
        "non_finite_value",
    )
    assert detail["safe_error_message"] == (
        "Channel 'Glucose (g/L)' at time '1': '1e308' g/L is too large to convert to mg/L."
    )
    with SessionLocal() as db:
        assert db.get(IngestionJob, job_id).error_detail["row_index"] == 1
        assert db.query(MeasurementRaw).filter(MeasurementRaw.job_id == job_id).count() == 0
    assert curated_codes(run_id) == set()


@pytest.mark.integration
def test_a_seeded_alias_resolves_a_spelling_the_catalog_does_not_hold(ingest_env, client):
    run_id = create_run("alias-unit-run")
    ingest(
        client,
        ingest_env,
        "alias.csv",
        "Time (h),Temperature (°C)\n0,37\n",
        run_id,
    )

    mapping = mapping_for(run_id, "Temperature (°C)")
    assert mapping.unit_resolution == "resolved"
    assert mapping.unit_symbol_raw == "°C"
    with SessionLocal() as db:
        # The built-in catalog spells Celsius `C`; `°C` reaches it only through the alias.
        assert db.query(Unit).filter(Unit.symbol == "°C").first() is None
        assert db.get(Unit, mapping.unit_id).symbol == "C"


@pytest.mark.integration
def test_an_operator_chosen_unit_survives_a_reprocess(ingest_env, client):
    run_id = create_run("operator-unit-run")
    detail = ingest(
        client,
        ingest_env,
        "operator.csv",
        "Time (h),Glucose\n0,1000\n",
        run_id,
    )
    assert detail["status"] == "completed", detail
    data_source_id = detail["data_source_id"]
    assert mapping_for(run_id, "Glucose").unit_resolution == "absent_default"

    # What PATCH /api/metric-mappings/{id} writes when a technician names the unit the
    # headerless column reports. `unit_symbol_raw` stays NULL: the header did not change.
    with SessionLocal() as db:
        mapping = db.get(MetricMapping, mapping_for(run_id, "Glucose").id)
        mapping.unit_id = db.query(Unit).filter(Unit.symbol == "mg/L").one().id
        mapping.unit_origin = "mapping"
        mapping.unit_resolution = "resolved"
        mapping.is_confirmed = True
        db.commit()

    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess",
        headers=keyed({"X-Api-Key": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    reprocessed = mapping_for(run_id, "Glucose")
    assert reprocessed.unit_resolution == "resolved"
    assert reprocessed.unit_symbol_raw is None

    row = normalized_rows(run_id, "Glucose")[0]
    assert row.unit_resolution == "resolved"
    assert row.value_numeric == 1.0
    assert row.original_value == 1000.0
    assert row.quality == "good"
    assert row.norm_metadata.get("unit_assumption") is None
    with SessionLocal() as db:
        assert db.get(Unit, row.unit_id).symbol == "g/L"
        assert db.get(Unit, row.original_unit_id).symbol == "mg/L"
    assert "glucose" in curated_codes(run_id)


def _scientific_unit_reasons(db, run_id):
    reason = measurement_ineligibility_reason(
        Measurement,
        MeasurementNormalized,
        unit_fingerprints=unit_evidence_fingerprints(db),
    )
    return db.scalars(
        select(reason)
        .select_from(Measurement)
        .outerjoin(
            MeasurementNormalized, MeasurementNormalized.id == Measurement.normalized_measurement_id
        )
        .where(Measurement.run_id == run_id)
        .order_by(Measurement.id)
    ).all()


@pytest.mark.integration
def test_authored_unit_evidence_survives_value_and_quality_corrections(ingest_env, client):
    run_id = create_run("recorded-unit-evidence")
    ingest(client, ingest_env, "evidence.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        assert _scientific_unit_reasons(db, run_id) == [None]
        measurement = db.query(Measurement).filter(Measurement.run_id == run_id).one()
        measurement.value_numeric = 2.5
        measurement.quality = "bad"
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == [None]


@pytest.mark.integration
@pytest.mark.parametrize(
    "header,expected",
    [("Glucose", "reported_unit_missing"), ("Glucose (mg/L)", "unit_evidence_unreviewed")],
)
def test_defaults_and_unproved_historical_generations_stay_ineligible(
    ingest_env, client, header, expected
):
    run_id = create_run("unproved-unit-evidence")
    ingest(client, ingest_env, "unproved.csv", f"Time (h),{header}\n0,1000\n", run_id)
    with SessionLocal() as db:
        normalized = (
            db.query(MeasurementNormalized)
            .join(Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id)
            .filter(Measurement.run_id == run_id)
            .one()
        )
        metadata = dict(normalized.norm_metadata)
        metadata.pop("scientific_unit_evidence")
        normalized.norm_metadata = metadata
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == [expected]


@pytest.mark.integration
def test_catalogue_change_invalidates_recorded_unit_evidence(ingest_env, client):
    run_id = create_run("stale-unit-evidence")
    ingest(client, ingest_env, "stale.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        assert _scientific_unit_reasons(db, run_id) == [None]
        unit = db.query(Unit).filter(Unit.symbol == "mg/L").one()
        unit.set_conversion_factor(Fraction(1, 100))
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["unit_evidence_unreviewed"]


@pytest.mark.integration
def test_review_is_generation_pinned_and_cannot_override_unknown_units(ingest_env, client):
    run_id = create_run("reviewed-unit-evidence")
    ingest(client, ingest_env, "reviewed.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        measurement = db.query(Measurement).filter(Measurement.run_id == run_id).one()
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        metadata = dict(normalized.norm_metadata)
        metadata.pop("scientific_unit_evidence")
        normalized.norm_metadata = metadata
        review = {
            "schema_version": 1,
            "decision": "safe",
            "manifest_digest": "a" * 64,
            "catalogue_fingerprint": unit_evidence_fingerprints(db)[
                str(measurement.measurement_type_id)
            ],
            "normalized_id": str(normalized.id),
            "unit_id": str(measurement.unit_id),
            "metric_id": str(measurement.measurement_type_id),
            "metric_version": measurement.measurement_type_version,
        }
        measurement.measurement_metadata = {"scientific_unit_review": review}
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == [None]
        review = {**review, "normalized_id": "00000000-0000-0000-0000-000000000001"}
        measurement.measurement_metadata = {"scientific_unit_review": review}
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["unit_evidence_unreviewed"]
        review = {**review, "normalized_id": str(normalized.id)}
        measurement.measurement_metadata = {"scientific_unit_review": review}
        normalized.unit_resolution = "explicit_unresolved"
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["reported_unit_unresolved"]


@pytest.mark.integration
def test_a_stored_unitless_review_does_not_admit_a_row_without_a_unit(ingest_env, client):
    run_id = create_run("stored-unitless-review")
    ingest(client, ingest_env, "unitless.csv", "Time (h),OD 600\n0,0.1\n", run_id)
    with SessionLocal() as db:
        measurement = db.query(Measurement).filter(Measurement.run_id == run_id).one()
        normalized = db.get(MeasurementNormalized, measurement.normalized_measurement_id)
        assert (normalized.unit_resolution, normalized.unit_id) == ("absent", None)
        measurement.measurement_metadata = {
            "scientific_unit_review": {
                "schema_version": 1,
                "decision": "safe",
                "manifest_digest": "b" * 64,
                "catalogue_fingerprint": unit_evidence_fingerprints(db)[
                    str(measurement.measurement_type_id)
                ],
                "normalized_id": str(measurement.normalized_measurement_id),
                "unit_id": None,
                "metric_id": str(measurement.measurement_type_id),
                "metric_version": measurement.measurement_type_version,
                "dimensionless": True,
            }
        }
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["reported_unit_missing"]
