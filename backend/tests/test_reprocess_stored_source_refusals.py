"""Guards behind the record producers fail the ingestion job, and the job stores nothing new."""

from __future__ import annotations

import io
import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core import profiled_samples
from app.core.csv_processor import CSVProcessor
from app.core.layout_profile.grammar import parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from app.db.database import SessionLocal
from app.models.domain import (
    AssayResult,
    IngestionJob,
    MeasurementChannel,
)
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, document, timestamp
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

CSV = "Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n2025-01-15T09:00:00,0.20\n"
SAMPLES_CSV = "Sample,Drawn,Glucose (g/L)\nS1,2026-03-29T01:30:00,4.2\nS2,2026-03-29T03:30:00,3.1\n"
SAMPLES_LAYOUT = document(
    ["Sample", "Drawn", "Glucose (g/L)"],
    [SAMPLE_CODE, timestamp(), analyte("glucose")],
    target="samples",
)


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units({"glucose": "g/L"})
    return key


def _upload(client, auth: str, run_id: str, name: str, content: str, **fields: str) -> dict:
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "run_id": run_id, **fields},
        files={"file": (name, io.BytesIO(content.encode()), "text/csv")},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    return response.json()


def _work(*, refused: bool) -> None:
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refused:
            with pytest.raises(CodedIngestionInputError):
                worker.run_once()
        else:
            assert worker.run_once() is not None


def _reprocess(client, auth: str, source_id: str) -> str:
    response = client.post(
        f"/api/ingestions/{source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    return response.json()["id"]


def _failed(client, auth: str, job_id: str) -> dict:
    detail = client.get(f"/api/ingestions/{job_id}", headers={"Authorization": auth})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert (body["status"], body["failure_kind"]) == ("dead_letter", "permanent")
    return body


def _measurements(run_id: str) -> list[tuple[str, float]]:
    with SessionLocal() as db:
        channels = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id == UUID(run_id))
        )
        return sorted((str(ch.ingestion_job_id), v) for ch in channels for v in ch.value)


def test_two_readings_of_one_metric_at_one_instant_in_one_acquisition_fail_the_job(
    auth, client, monkeypatch
):
    parse = CSVProcessor.parse_to_raw

    def repeating(self, *args, **kwargs):
        result = parse(self, *args, **kwargs)
        first = result["raw_records"][0]
        result["raw_records"].append({**first, "row_index": 9, "value_raw": "0.30"})
        return result

    monkeypatch.setattr(CSVProcessor, "parse_to_raw", repeating)
    run_id = create_run("duplicate metric instant")
    accepted = _upload(client, auth, run_id, "repeated.csv", CSV)
    _work(refused=True)

    body = _failed(client, auth, accepted["job_id"])
    assert body["error_code"] == "duplicate_timestamp"
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, UUID(accepted["job_id"])).error_detail
        source_id = UUID(accepted["data_source_id"])
        stored = db.query(MeasurementChannel).filter(MeasurementChannel.data_source_id == source_id)
        assert stored.count() == 0
    assert (detail["metric"], detail["columns"], detail["row_indexes"]) == (
        "od_600",
        ["OD 600", "OD 600"],
        [0, 9],
    )
    assert detail["ts_utc"] == "2025-01-15T08:00:00+00:00"
    assert _measurements(run_id) == []


def test_a_channel_token_a_release_describes_differently_fails_the_reprocess(
    auth, client, monkeypatch
):
    parse = CSVProcessor.parse_to_raw
    stored = {"header": "OD 600", "unit": "AU"}

    def described(self, *args, **kwargs):
        result = parse(self, *args, **kwargs)
        for record in result["raw_records"]:
            record["channel_descriptor"] = stored
        return result

    run_id = create_run("channel token collision")
    with monkeypatch.context() as earlier:
        earlier.setattr(CSVProcessor, "parse_to_raw", described)
        accepted = _upload(client, auth, run_id, "od.csv", CSV)
        _work(refused=False)
    kept = _measurements(run_id)

    job_id = _reprocess(client, auth, accepted["data_source_id"])
    _work(refused=True)

    body = _failed(client, auth, job_id)
    assert body["error_code"] == "channel_token_collision"
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        new_channels = db.query(MeasurementChannel).filter(
            MeasurementChannel.ingestion_job_id == UUID(job_id)
        )
        assert new_channels.count() == 0
    assert (detail["channel"], detail["stored_descriptor"], detail["declared_descriptor"]) == (
        "OD 600",
        stored,
        None,
    )
    assert _measurements(run_id) == kept


def _no_longer_a_profile(_text: str):
    raise LayoutRefusal("layout_profile_invalid", "grammar_version 1 is retired", {})


def _a_timeseries_profile(text: str):
    return parse_profile(text).model_copy(update={"target": "timeseries"})


@pytest.mark.parametrize(
    "reread", [_no_longer_a_profile, _a_timeseries_profile], ids=["not_a_profile", "not_samples"]
)
def test_a_samples_profile_a_release_no_longer_reads_fails_the_reprocess(
    auth, client, monkeypatch, reread
):
    run_id = create_run("stale samples profile")
    fields = {"file_kind": "assay", "layout_profile": json.dumps(SAMPLES_LAYOUT)}
    accepted = _upload(client, auth, run_id, "samples.csv", SAMPLES_CSV, **fields)
    _work(refused=False)
    source_id = UUID(accepted["data_source_id"])

    monkeypatch.setattr(profiled_samples, "parse_profile", reread)
    job_id = _reprocess(client, auth, accepted["data_source_id"])
    with SessionLocal() as db, pytest.raises(Exception, match="unavailable parser profile"):
        IngestionWorker(db, heartbeat_session_factory=None).run_once()

    body = _failed(client, auth, job_id)
    assert body["error_code"] == "source_interpretation_unsupported"
    with SessionLocal() as db:
        detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        results = db.scalars(select(AssayResult).where(AssayResult.data_source_id == source_id))
        assert sorted(result.value_numeric for result in results) == [3.1, 4.2]
    assert detail["parser_version"] == "fermplot_samples_table_v2"
