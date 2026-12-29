"""Time-series unit resolution through the real upload and worker path (#634)."""

from fractions import Fraction
from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.workers.ingestion import IngestionWorker
from tests.channel_eligibility_fixtures import channel_point_reasons
from tests.unit_resolution_support import (
    GREEK_MU,
    MICRO_SIGN,
    adopt_default_units,
    channel_rows,
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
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
    # `metric_mappings.unit_symbol_raw` is varchar(50), so an unclamped header would fail.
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

    assert channel_rows(run_id, "Glucose (grams/L)") == []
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
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
        headers={"Authorization": ingest_env},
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
        assert db.get_one(Unit, upper.unit_id).symbol == "RPM"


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
    assert channel_rows(sign_run, f"Glucose ({MICRO_SIGN}g/L)")[0].value == [1.0]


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
                db.get_one(MeasurementType, mapping.measurement_type_id).code,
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
    glucose = channel_rows(run_id, "Glucose [mg/L]")[0]
    assert (glucose.unit_resolution, glucose.value) == ("resolved", [1.0])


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
        assert db.get_one(Unit, glucose.unit_id).symbol == "g/L"

    glucose_ch = channel_rows(run_id, "Glucose")[0]
    assert glucose_ch.unit_resolution == "absent_default"
    assert glucose_ch.source_unit_id is None
    assert glucose_ch.unit_evidence is not None
    assert glucose_ch.unit_evidence["unit_origin"] == "metric_default"
    assert glucose_ch.quality is None

    od_mapping = mapping_for(run_id, "OD 600")
    assert od_mapping.unit_resolution == "absent"
    assert od_mapping.unit_id is None
    od_ch = channel_rows(run_id, "OD 600")[0]
    assert od_ch.unit_resolution == "absent"
    assert od_ch.unit_id is None
    assert od_ch.unit_evidence is not None
    assert od_ch.unit_evidence["unit_resolution"] == "absent"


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
    assert channel_rows(run_id, "Glucose (°C)") == []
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
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
        headers={"Authorization": ingest_env},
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

    ch = channel_rows(run_id, "Glucose (mg/L)")[0]
    assert ch.value == [1.0]
    assert ch.source_value == [1000.0]
    assert ch.quality is None
    with SessionLocal() as db:
        assert db.get_one(Unit, ch.source_unit_id).symbol == "mg/L"
        assert db.get_one(Unit, ch.unit_id).symbol == "g/L"


@pytest.mark.integration
def test_a_reading_too_large_for_the_metric_unit_fails_the_job_naming_the_cell(ingest_env, client):
    adopt_default_units({"glucose": "mg/L"})
    run_id = create_run("overflowing-unit-run")
    csv = "Time (h),Glucose (g/L)\n0,1\n1,1e308\n"
    response = upload(client, ingest_env, "overflow.csv", csv, run_id)
    with SessionLocal() as db, pytest.raises(CodedIngestionInputError, match="to convert to mg/L"):
        IngestionWorker(db, heartbeat_session_factory=None).run_once()

    job_id = response.json()["job_id"]
    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": ingest_env}).json()
    assert (detail["status"], detail["job_attempt"], detail["error_code"]) == (
        "dead_letter",
        1,
        "non_finite_value",
    )
    assert detail["safe_error_message"] == (
        "Channel 'Glucose (g/L)' at time '1': '1e308' g/L is too large to convert to mg/L."
    )
    with SessionLocal() as db:
        assert db.get_one(IngestionJob, job_id).error_detail["row_index"] == 1
        assert (
            db.query(MeasurementChannel)
            .filter(MeasurementChannel.ingestion_job_id == job_id)
            .count()
            == 0
        )
    assert curated_codes(run_id) == set()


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
        mapping = db.get_one(MetricMapping, mapping_for(run_id, "Glucose").id)
        mapping.unit_id = db.query(Unit).filter(Unit.symbol == "mg/L").one().id
        mapping.unit_origin = "mapping"
        mapping.unit_resolution = "resolved"
        mapping.is_confirmed = True
        db.commit()

    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    reprocessed = mapping_for(run_id, "Glucose")
    assert reprocessed.unit_resolution == "resolved"
    assert reprocessed.unit_symbol_raw is None

    ch = channel_rows(run_id, "Glucose")[0]
    assert ch.unit_resolution == "resolved"
    assert ch.value == [1.0]
    assert ch.source_value == [1000.0]
    assert ch.quality is None
    assert ch.unit_evidence is not None
    assert ch.unit_evidence["unit_origin"] == "mapping"
    with SessionLocal() as db:
        assert db.get_one(Unit, ch.unit_id).symbol == "g/L"
        assert db.get_one(Unit, ch.source_unit_id).symbol == "mg/L"
    assert "glucose" in curated_codes(run_id)


def _scientific_unit_reasons(db, run_id):
    return list(
        channel_point_reasons(db, UUID(str(run_id)), unit_evidence_fingerprints(db)).values()
    )


@pytest.mark.integration
def test_authored_unit_evidence_survives_value_and_quality_corrections(ingest_env, client):
    run_id = create_run("recorded-unit-evidence")
    ingest(client, ingest_env, "evidence.csv", "Time (h),Glucose (mg/L)\n0,1000\n", run_id)
    with SessionLocal() as db:
        assert _scientific_unit_reasons(db, run_id) == [None]
        channel = db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).one()
        channel.value = [2.5]
        channel.quality = [CHANNEL_QUALITY_CODES.index("bad")]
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
        channel = db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).one()
        channel.unit_evidence = None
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
        channel = db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).one()
        channel.unit_evidence = None
        group = {
            "decision": "safe",
            "manifest_digests": ["a" * 64],
            "catalogue_fingerprint": unit_evidence_fingerprints(db)[
                str(channel.measurement_type_id)
            ],
            "unit_id": str(channel.unit_id),
            "metric_id": str(channel.measurement_type_id),
            "metric_version": channel.measurement_type_version,
            "rows": [[0, 0]],
        }
        channel.unit_review = {"schema_version": 2, "groups": [group]}
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == [None]
        channel.unit_review = {
            "schema_version": 2,
            "groups": [{**group, "unit_id": "00000000-0000-0000-0000-000000000001"}],
        }
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["unit_evidence_unreviewed"]
        channel.unit_review = {"schema_version": 2, "groups": [group]}
        channel.unit_resolution = "explicit_unresolved"
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["reported_unit_unresolved"]


@pytest.mark.integration
def test_a_stored_unitless_review_does_not_admit_a_row_without_a_unit(ingest_env, client):
    run_id = create_run("stored-unitless-review")
    ingest(client, ingest_env, "unitless.csv", "Time (h),OD 600\n0,0.1\n", run_id)
    with SessionLocal() as db:
        channel = db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).one()
        assert (channel.unit_resolution, channel.unit_id) == ("absent", None)
        channel.unit_review = {
            "schema_version": 2,
            "groups": [
                {
                    "decision": "safe",
                    "manifest_digests": ["b" * 64],
                    "catalogue_fingerprint": unit_evidence_fingerprints(db)[
                        str(channel.measurement_type_id)
                    ],
                    "unit_id": None,
                    "metric_id": str(channel.measurement_type_id),
                    "metric_version": channel.measurement_type_version,
                    "dimensionless": True,
                    "rows": [[0, 0]],
                }
            ],
        }
        db.flush()
        assert _scientific_unit_reasons(db, run_id) == ["reported_unit_missing"]
