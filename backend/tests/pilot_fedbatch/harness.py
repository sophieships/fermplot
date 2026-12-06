"""Upload the pilot as lab sources and record its samples and events."""

import json
from collections import defaultdict
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import MeasurementChannel, MeasurementType
from tests.ingestion_job_fixtures import ingestion_job_loop
from tests.layout_profile_fixtures import (
    SAMPLE_CODE,
    SERIES_KEY,
    analyte,
    document,
    timestamp,
    value,
)
from tests.pilot_fedbatch.forward import CASE, to_minute
from tests.pilot_fedbatch.writer import CONTROLLER, OFFLINE, SAMPLED_VOLUME, sample_code
from tests.unit_resolution_support import adopt_default_units, keyed
from tests.upload_fixtures import _approved_revision, _promote, _stage, metric_rule

CHANNELS = {
    "Broth mass (g)": ("vessel_weight", "g"),
    "Feed pump total (mL)": ("pilot_feed_total", "mL"),
    "Feed bottle (g)": ("feed_bottle_mass", "g"),
    "Base pump total (mL)": ("pilot_base_total", "mL"),
    "Base bottle (g)": ("base_bottle_mass", "g"),
    "Air flow (mol/h)": ("airflow_lpm", "mol/h"),
    "O2 out (%)": ("o2_percent", "%"),
    "CO2 out (%)": ("co2_percent", "%"),
    "DO (%)": ("do", "%"),
    "pH (pH)": ("ph", "pH"),
    "Temperature (C)": ("temperature", "C"),
    "Stirrer (rpm)": ("agitation", "RPM"),
    "OUR (mol/h)": ("vessel_our", "mol/h"),
    "CER (mol/h)": ("vessel_cer", "mol/h"),
    "RQ (1)": ("pilot_rq", "1"),
}
OFFLINE_ASSAYS = {
    "Density (g/L)": ("broth_density", "g/L"),
    "DCW (g/L)": ("dry_cell_weight", "g/L"),
    "OD600 (AU)": ("od_600", "AU"),
    "Threonine (g/L)": ("pilot_threonine", "g/L"),
    "Acetate (g/L)": ("acetate_conc", "g/L"),
    "Xylose (g/L)": ("pilot_xylose", "g/L"),
}
CEDEX_ASSAYS = {"GLC3B": ("glucose", "g/L"), "NH3B": ("ammonia_conc", "mM")}
XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def prepare_catalog(engine):
    pilot_metrics = (
        (
            "pilot_feed_total",
            "Feed pump total",
            "process_variable",
            "cumulative_volume_delivered",
            None,
        ),
        (
            "pilot_base_total",
            "Base pump total",
            "process_variable",
            "cumulative_volume_delivered",
            None,
        ),
        ("pilot_rq", "Reported molar respiratory quotient", "process_variable", None, None),
        ("pilot_threonine", "L-threonine by HPLC", "offline_assay", "concentration", "l_threonine"),
        ("pilot_xylose", "Xylose by HPLC", "offline_assay", "concentration", "d_xylose"),
    )
    with Session(engine) as db:
        for code, name, category, kind, species in pilot_metrics:
            db.add(
                MeasurementType(
                    code=code,
                    name=name,
                    measurement_category=category,
                    quantity_kind=kind,
                    species=species,
                )
            )
        db.commit()
    adopt_default_units(
        dict(
            [
                *CHANNELS.values(),
                *OFFLINE_ASSAYS.values(),
                *CEDEX_ASSAYS.values(),
                ("sampled_volume", "L"),
            ]
        )
    )


def controller_layout(variant: dict) -> dict:
    headers = [*CONTROLLER, SAMPLED_VOLUME] if variant.get("add_sample_total") else CONTROLLER
    return document(
        list(headers),
        [timestamp(), SERIES_KEY, *(value() for _ in headers[2:])],
        delimiter="semicolon",
        decimal=",",
        missing=tuple(variant.get("profile_missing", ())),
    )


def offline_layout() -> dict:
    body = document(
        list(OFFLINE),
        [
            SAMPLE_CODE,
            timestamp(),
            *({"role": "unread", "reason": "text"},) * 3,
            *(analyte(metric, unit) for metric, unit in OFFLINE_ASSAYS.values()),
        ],
        target="samples",
    )
    body["container"] = {
        "kind": "workbook",
        "sheet": CASE["files"]["offline"]["samples_sheet"],
        "header_rows": 1,
    }
    return body


def _completed(client, response):
    assert response.status_code == 202, response.text
    # The worker loop renews the lease while a large file ingests, as in production.
    assert ingestion_job_loop(engine).run_once() is True
    job_id = response.json()["job_id"]
    detail = client.get(f"/api/ingestions/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "completed", detail.text


def upload_controller(client, run_id, path, variant):
    rules = {header: metric_rule(metric, unit) for header, (metric, unit) in CHANNELS.items()}
    if variant.get("add_sample_total"):
        rules[SAMPLED_VOLUME] = metric_rule("sampled_volume", "mL")
    staged = _stage(client, {}, content=path.read_bytes(), filename=path.name, media="text/csv")
    assert staged.status_code == 201, staged.text
    staged_id = staged.json()["result"]["id"]
    _, revision = _approved_revision(
        client,
        {},
        staged_id,
        controller_layout(variant),
        name="Pilot controller",
        channels=rules,
    )
    _completed(
        client,
        _promote(
            client,
            {},
            staged_id,
            run_id,
            source_profile_revision_id=revision,
            file_kind="timeseries",
            timezone=CASE["timezone"],
        ),
    )


def upload_offline(client, run_id, directory):
    path = directory / CASE["files"]["offline"]["name"]
    _completed(
        client,
        client.post(
            "/api/upload",
            data={
                "run_id": run_id,
                "timezone": CASE["timezone"],
                "file_kind": "assay",
                "layout_profile": json.dumps(offline_layout()),
            },
            files={"file": (path.name, path.read_bytes(), XLSX_MEDIA)},
            headers=keyed({}),
        ),
    )


def upload_cedex(client, run_id, directory):
    path = directory / CASE["files"]["cedex"]["name"]
    reader = {
        "reader": "cedex_bio_ht",
        "analytes": {test: metric for test, (metric, _) in CEDEX_ASSAYS.items()},
    }
    _completed(
        client,
        client.post(
            "/api/upload",
            data={
                "run_id": run_id,
                "timezone": CASE["timezone"],
                "file_kind": "assay",
                "assay_reader": json.dumps(reader),
            },
            files={"file": (path.name, path.read_bytes(), "text/plain")},
            headers=keyed({}),
        ),
    )


def write_samples(client, run_id):
    for hour in CASE["samples"]["hours"]:
        response = client.post(
            f"/api/runs/{run_id}/samples",
            json={
                "sample_code": sample_code(to_minute(hour)),
                "sample_time_hours": hour,
                "sample_ts_utc": (CASE["start"] + timedelta(hours=hour)).isoformat(),
                "volume_ml": CASE["samples"]["volume_ml"],
            },
            headers=keyed({}),
        )
        assert response.status_code == 201, response.text


def write_events(client, run_id):
    for event_type, event in CASE["events"].items():
        description = event["label"]
        if "volume_l" in event:
            description += f" ({event['volume_l']:.3f} L)"
        response = client.post(
            f"/api/runs/{run_id}/events",
            json={
                "event_type": event_type,
                "event_ts_utc": (CASE["start"] + timedelta(hours=event["hour"])).isoformat(),
                "description": description,
            },
            headers=keyed({}),
        )
        assert response.status_code == 201, response.text


def read_channels(engine, run_id):
    statement = (
        select(MeasurementType.code, MeasurementChannel)
        .join(MeasurementType, MeasurementChannel.measurement_type_id == MeasurementType.id)
        .where(MeasurementChannel.run_id == UUID(run_id))
        .order_by(MeasurementChannel.chunk_no)
    )
    grouped = defaultdict(list)
    with Session(engine) as db:
        for code, channel in db.execute(statement):
            grouped[code].append(channel)
    return grouped


def listed(client, run_id, resource, **params):
    response = client.get(f"/api/runs/{run_id}/{resource}", params=params)
    assert response.status_code == 200, response.text
    return response.json()[resource.replace("-", "_")]
