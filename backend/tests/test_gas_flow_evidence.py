"""Scientific reads require current channel-binding evidence for gas flows."""

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Unit,
    UnitResolutionState,
)
from app.services import ingestion_pipeline, source_file_preview
from app.services.column_resolution import ColumnResolution
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    run_data_admission,
    stored_unit_values,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env
from tests.upload_fixtures import _preview, _staged, metric_rule
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration


def _legacy_setpoint(client, auth, run_id, monkeypatch):
    def bind_legacy_setpoint(db, *_args, **_kwargs):
        metric = db.scalars(select(MeasurementType).filter_by(code="airflow_lpm")).one()
        unit_id = db.scalar(select(Unit.id).filter_by(symbol="NL/min 0°C 1 atm"))
        return ColumnResolution(
            metric, "exact", 100.0, None, unit_id, UnitResolutionState.RESOLVED, "mapping"
        )

    with SessionLocal() as db:
        db.scalars(select(MeasurementType).filter_by(code="airflow_lpm")).one().quantity_kind = None
        db.commit()
    with monkeypatch.context() as patch:
        patch.setattr(ingestion_pipeline, "bind_channel", bind_legacy_setpoint)
        detail = ingest(client, auth, "legacy.csv", "Time (h),Air Flow (setpoint)\n0,1.0\n", run_id)
    with SessionLocal() as db:
        db.scalars(
            select(MeasurementType).filter_by(code="airflow_lpm")
        ).one().quantity_kind = "inlet_gas_flow"
        db.commit()
    assert detail["status"] == "completed", detail
    return detail


def _airflow_channel(db, run_id):
    return db.scalars(
        select(MeasurementChannel)
        .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .where(MeasurementChannel.run_id == UUID(run_id), MeasurementType.code == "airflow_lpm")
    ).one()


@pytest.fixture
def fresh_airflow(gas_flow_ingest_env, client):
    run_id = create_run("fresh airflow evidence")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        "Time (h),Air Flow [NL/min 0°C 1 atm]\n0,1.0\n",
        run_id,
    )
    assert detail["status"] == "completed", detail
    return run_id


def test_unchecked_setpoint_stays_withheld_when_empty_reprocessing_preserves_it(
    gas_flow_ingest_env, client, monkeypatch
):
    run_id = create_run("preserved legacy setpoint")
    detail = _legacy_setpoint(client, gas_flow_ingest_env, run_id, monkeypatch)
    with SessionLocal() as db:
        channel = _airflow_channel(db, run_id)
        assert channel.column_name == "Air Flow (setpoint)"
        assert "gas_flow_check" not in channel.unit_evidence
        generation = channel.ingestion_job_id
    assert stored_unit_values(run_id, "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([2.676902004377556], rel=1e-9, abs=0),
    )
    before = run_data_admission(client, gas_flow_ingest_env, run_id)

    response = client.post(
        f"/api/ingestions/{detail['data_source_id']}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": gas_flow_ingest_env}),
    )
    assert response.status_code in {200, 202}, response.text
    with SessionLocal() as db, pytest.raises(ingestion_pipeline.CodedIngestionInputError):
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with SessionLocal() as db:
        job = db.get_one(IngestionJob, UUID(response.json()["id"]))
        assert job.status == "dead_letter"
        assert job.error_detail is not None
        assert job.error_detail["code"] == "no_columns_matched_metric_catalog"
        assert _airflow_channel(db, run_id).ingestion_job_id == generation

    assert before == ({}, [("airflow_lpm", "gas_flow_unchecked", 1)])
    assert run_data_admission(client, gas_flow_ingest_env, run_id) == (
        {},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


def test_fresh_airflow_records_a_header_check_and_reads_in_molar_flow(
    gas_flow_ingest_env, client, fresh_airflow
):
    with SessionLocal() as db:
        assert _airflow_channel(db, fresh_airflow).unit_evidence.get("gas_flow_check") == {
            "version": 2,
            "role": "inlet_gas_flow",
            "unit_origin": "header",
        }
    assert run_data_admission(client, gas_flow_ingest_env, fresh_airflow) == (
        {"airflow_lpm": pytest.approx([2.676902004377556], rel=1e-9, abs=0)},
        [],
    )


@pytest.mark.parametrize("check_version", [None, 0], ids=["missing", "stale"])
def test_normalization_keeps_the_binding_check_evidence(
    gas_flow_ingest_env, client, monkeypatch, check_version
):
    bind = ingestion_pipeline.bind_channel

    def bind_with_legacy_evidence(*args, **kwargs):
        bound = bind(*args, **kwargs)
        assert bound is not None
        return replace(
            bound,
            gas_flow_stamp=None
            if check_version is None
            else {"version": check_version, "role": "inlet_gas_flow", "unit_origin": "header"},
        )

    monkeypatch.setattr(ingestion_pipeline, "bind_channel", bind_with_legacy_evidence)
    run_id = create_run("binding check evidence")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        "Time (h),Air Flow [NL/min 0°C 1 atm]\n0,1.0\n",
        run_id,
    )
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        evidence = _airflow_channel(db, run_id).unit_evidence
        if check_version is None:
            assert "gas_flow_check" not in evidence
        else:
            assert evidence["gas_flow_check"] == {
                "version": 0,
                "role": "inlet_gas_flow",
                "unit_origin": "header",
            }
    assert run_data_admission(client, gas_flow_ingest_env, run_id) == (
        {},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


@pytest.mark.parametrize(
    ("version", "role"), [(1, "inlet_gas_flow"), (2, "inlet_gas_flow_setpoint")]
)
def test_scientific_read_withholds_airflow_with_a_stale_check(
    gas_flow_ingest_env, client, fresh_airflow, version, role
):
    with SessionLocal() as db:
        channel = _airflow_channel(db, fresh_airflow)
        channel.unit_evidence = {
            **channel.unit_evidence,
            "gas_flow_check": {"version": version, "role": role, "unit_origin": "header"},
        }
        db.commit()
    assert run_data_admission(client, gas_flow_ingest_env, fresh_airflow) == (
        {},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


def test_safe_unit_review_cannot_admit_unchecked_airflow(
    gas_flow_ingest_env, client, fresh_airflow
):
    with SessionLocal() as db:
        channel = _airflow_channel(db, fresh_airflow)
        evidence = dict(channel.unit_evidence)
        evidence.pop("gas_flow_check", None)
        channel.unit_evidence = {**evidence, "catalogue_fingerprint": "0" * 64}
        metric_id = str(channel.measurement_type_id)
        channel.unit_review = {
            "schema_version": 2,
            "groups": [
                {
                    "metric_id": metric_id,
                    "metric_version": channel.measurement_type_version,
                    "unit_id": str(channel.unit_id),
                    "decision": "safe",
                    "catalogue_fingerprint": unit_evidence_fingerprints(db)[metric_id],
                    "manifest_digests": ["1" * 64],
                    "rows": [[0, 0]],
                }
            ],
        }
        db.commit()
    assert run_data_admission(client, gas_flow_ingest_env, fresh_airflow) == (
        {},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


def test_same_read_admits_unstamped_glucose_and_withholds_unstamped_airflow(
    gas_flow_ingest_env, client
):
    run_id = create_run("gas evidence scope")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "mixed.csv",
        "Time (h),Air Flow [NL/min 0°C 1 atm],Glucose [g/L]\n0,1.0,3.0\n",
        run_id,
    )
    assert detail["status"] == "completed", detail
    with SessionLocal() as db:
        airflow = _airflow_channel(db, run_id)
        evidence = dict(airflow.unit_evidence)
        evidence.pop("gas_flow_check", None)
        airflow.unit_evidence = evidence
        glucose = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.run_id == UUID(run_id),
                MeasurementChannel.column_name == "Glucose [g/L]",
            )
        ).one()
        assert glucose.unit_evidence is not None
        assert "gas_flow_check" not in glucose.unit_evidence
        db.commit()
    assert run_data_admission(client, gas_flow_ingest_env, run_id) == (
        {"glucose": [3.0]},
        [("airflow_lpm", "gas_flow_unchecked", 1)],
    )


def test_preview_withholds_airflow_when_its_binding_has_no_check(profiling, client, monkeypatch):
    headers = profiling.session()
    adopt_default_units({"airflow_lpm": "mol/h"})
    header = "Air Flow [Nl/min]"
    staged_id = _staged(client, headers, "flow.csv", b"Time (h),Air Flow [Nl/min]\n0,1.0\n")
    layout = document(["Time (h)", header], [HOURS, value()])
    rules = {header: metric_rule("airflow_lpm", "NL/min 0°C 1 atm")}
    preview = _preview(client, headers, staged_id, layout, "UTC", channels=rules)
    assert preview.status_code == 200, preview.text
    assert preview.json()["series"][0]["withheld"] is None

    bind = source_file_preview.bind_channel

    def bind_without_check(*args, **kwargs):
        bound = bind(*args, **kwargs)
        assert bound is not None
        return ColumnResolution(
            bound.metric,
            bound.method,
            bound.confidence,
            bound.candidates,
            bound.unit_id,
            bound.unit_state,
            bound.unit_origin,
        )

    monkeypatch.setattr(source_file_preview, "bind_channel", bind_without_check)
    preview = _preview(client, headers, staged_id, layout, "UTC", channels=rules)
    assert preview.status_code == 200, preview.text
    assert preview.json()["series"][0]["withheld"] == "gas_flow_unchecked"
