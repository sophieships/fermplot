"""Shared ingestion and observation path for the value-fidelity oracle."""

from __future__ import annotations

import io
import json
import math
import os
import secrets
import tempfile
from datetime import UTC, datetime
from fractions import Fraction
from itertools import accumulate
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

FIXTURE_DIR = (
    Path(__file__).resolve().parents[2] / "docs" / "contracts" / "fixtures" / "value-fidelity"
)
CREATED_AT = datetime(2026, 9, 2, tzinfo=UTC)
UPLOAD_ANCHOR = datetime(2025, 1, 1, 8, tzinfo=UTC)
FAHRENHEIT_ID = UUID("68600000-0000-4000-8000-0000000000f1")
FAHRENHEIT_FACTOR = Fraction(5, 9)
FAHRENHEIT_OFFSET = Fraction(-160, 9)
FILE_SPECS = {
    "relative.csv": {
        "run_id": UUID("68600000-0000-4000-8000-000000000002"),
        "run_name": "Value fidelity relative",
        "timezone": "UTC",
    },
    "timestamped.csv": {
        "run_id": UUID("68600000-0000-4000-8000-000000000001"),
        "run_name": "Value fidelity timestamped",
        "timezone": "America/Los_Angeles",
    },
}


def _stable_json(value: Any, level: int = 0) -> str:
    """Render JSON with sorted keys and Python's exact binary64 ``repr``."""
    indent = "  " * level
    child_indent = "  " * (level + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        items = [
            f"{child_indent}{json.dumps(key, ensure_ascii=False)}: "
            f"{_stable_json(value[key], level + 1)}"
            for key in sorted(value)
        ]
        return "{\n" + ",\n".join(items) + f"\n{indent}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        items = [f"{child_indent}{_stable_json(item, level + 1)}" for item in value]
        return "[\n" + ",\n".join(items) + f"\n{indent}]"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("The fidelity oracle cannot encode a non-finite float")
        return repr(value)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"Unsupported oracle value: {type(value).__name__}")


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _configure_catalog() -> None:
    from app.db.database import SessionLocal
    from app.models.domain import MeasurementType, Unit

    with SessionLocal() as db:
        celsius = db.query(Unit).filter(Unit.symbol == "C").one()
        fahrenheit = db.get(Unit, FAHRENHEIT_ID)
        if fahrenheit is None:
            fahrenheit = Unit(id=FAHRENHEIT_ID, symbol="°F", name="degree Fahrenheit")
            db.add(fahrenheit)
        fahrenheit.unit_type = "temperature"
        fahrenheit.set_conversion_factor(FAHRENHEIT_FACTOR)
        fahrenheit.set_conversion_offset(FAHRENHEIT_OFFSET)
        fahrenheit.base_unit_id = celsius.id
        temperature = db.query(MeasurementType).filter(MeasurementType.code == "temperature").one()
        temperature.default_unit_id = celsius.id
        # The oracle pins value round-trips, so it runs without the seeded default
        # quality rules (#1029); those have their own tests in test_ingestion_pipeline.py.
        temperature.quality_rules = []
        temperature.valid_range_min = None
        temperature.valid_range_max = None
        for code, symbol in (("glucose", "g/L"), ("product", "kg")):
            metric = db.query(MeasurementType).filter(MeasurementType.code == code).one()
            metric.default_unit_id = db.query(Unit).filter(Unit.symbol == symbol).one().id
            metric.quality_rules = []
        db.commit()


def _create_run(filename: str) -> None:
    from app.db.database import SessionLocal
    from app.models.domain import Measurement, Run, UploadedFile
    from tests.unit_resolution_support import INGEST_WORKSPACE_ID

    spec = FILE_SPECS[filename]
    with SessionLocal() as db:
        existing = db.get(Run, spec["run_id"])
        if existing is not None:
            db.query(Measurement).filter(Measurement.run_id == existing.id).delete()
            db.delete(existing)
            db.flush()
        db.query(UploadedFile).filter(UploadedFile.filename == filename).delete()
        db.add(
            Run(
                id=spec["run_id"],
                workspace_id=INGEST_WORKSPACE_ID,
                name=spec["run_name"],
                status="completed",
                timezone=spec["timezone"],
                created_at=CREATED_AT,
                updated_at=CREATED_AT,
            )
        )
        db.commit()


def _post_upload(auth: str, client: Any, filename: str) -> dict[str, Any]:
    spec = FILE_SPECS[filename]
    content = (FIXTURE_DIR / filename).read_bytes()
    response = client.post(
        "/api/upload",
        data={"run_id": str(spec["run_id"]), "timezone": str(spec["timezone"])},
        files={"file": (filename, io.BytesIO(content), "text/csv")},
        headers={"Authorization": auth, "Idempotency-Key": str(uuid4())},
    )
    if response.status_code != 202:
        raise RuntimeError(f"Upload failed for {filename}: {response.text}")
    return response.json()


def _run_next_ingestion() -> None:
    from app.db.database import SessionLocal
    from app.models.domain import IngestionJob
    from app.workers.ingestion import IngestionWorker

    with SessionLocal() as db:
        result = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        if not isinstance(result, IngestionJob) or result.status != "completed":
            raise RuntimeError(f"Ingestion did not complete: {result!r}")


def _set_upload_anchor(data_source_id: str) -> None:
    from app.db.database import SessionLocal
    from app.models.domain import DataSource

    with SessionLocal() as db:
        source = db.get(DataSource, UUID(data_source_id))
        if source is None:
            raise RuntimeError(f"Data source {data_source_id} was not committed")
        source.ingested_at = UPLOAD_ANCHOR
        db.commit()


def _observed_rows(data_source_id: str) -> dict[str, list[dict[str, object]]]:
    from app.db.database import SessionLocal
    from app.models.domain import Measurement, MeasurementNormalized, MeasurementRaw, Unit

    source_id = UUID(data_source_id)
    with SessionLocal() as db:
        raw_rows = (
            db.query(MeasurementRaw)
            .filter(MeasurementRaw.data_source_id == source_id)
            .order_by(MeasurementRaw.column_name, MeasurementRaw.row_index)
            .all()
        )
        normalized_rows = (
            db.query(MeasurementNormalized, MeasurementRaw, Unit.symbol)
            .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
            .outerjoin(Unit, MeasurementNormalized.original_unit_id == Unit.id)
            .filter(MeasurementNormalized.data_source_id == source_id)
            .order_by(MeasurementRaw.column_name, MeasurementRaw.row_index)
            .all()
        )
        curated_rows = (
            db.query(Measurement, MeasurementRaw)
            .join(
                MeasurementNormalized,
                Measurement.normalized_measurement_id == MeasurementNormalized.id,
            )
            .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
            .filter(MeasurementNormalized.data_source_id == source_id)
            .order_by(MeasurementRaw.column_name, MeasurementRaw.row_index)
            .all()
        )

        return {
            "measurements": [
                {
                    "quality": row.quality,
                    "row_index": raw.row_index,
                    "time_hours": row.time_hours,
                    "ts_utc": _iso(row.ts_utc),
                    "value_numeric": row.value_numeric,
                    "variable": raw.column_name,
                }
                for row, raw in curated_rows
            ],
            "measurements_normalized": [
                {
                    "original_unit": original_unit,
                    "original_value": row.original_value,
                    "row_index": raw.row_index,
                    "validation_flags": row.validation_flags,
                    "value_numeric": row.value_numeric,
                    "variable": raw.column_name,
                }
                for row, raw, original_unit in normalized_rows
            ],
            "measurements_raw": [
                {
                    "row_index": row.row_index,
                    "time_raw": row.time_raw,
                    "value_numeric": row.value_numeric,
                    "value_raw": row.value_raw,
                    "variable": row.column_name,
                }
                for row in raw_rows
            ],
        }


def ingest_file(client: Any, filename: str, auth: str) -> dict[str, Any]:
    """Upload one fixture through the HTTP endpoint and run its ingestion to completion."""
    _configure_catalog()
    _create_run(filename)
    accepted = _post_upload(auth, client, filename)
    _set_upload_anchor(accepted["data_source_id"])
    _run_next_ingestion()
    return accepted


def decode_origins(origins):
    if isinstance(origins, list):
        return origins
    common = {key: value for key, value in origins.items() if key != "row_steps"}
    return [{**common, "row_index": index} for index in accumulate(origins["row_steps"])]


def decode_assay_groups(groups):
    indexed = []
    for group in groups:
        for position, result_id, sample_id, origin, reported, canonical, quality, censoring in zip(
            group["positions"],
            group["ids"],
            group["sample_ids"],
            group["observation_origins"],
            group["reported_values"],
            group["canonical_values"],
            group["qualities"],
            group["censoring"],
            strict=True,
        ):
            indexed.append(
                (
                    position,
                    {
                        "descriptor": group["descriptor"],
                        "acquisition_id": group["acquisition_id"],
                        "metric_code": group["metric_code"],
                        "metric_display_name": group["metric_display_name"],
                        "canonical_status": group["canonical_status"],
                        "unit_symbol": group["unit_symbol"],
                        "id": result_id,
                        "sample_id": sample_id,
                        "observation_origin": origin,
                        "value_numeric": reported,
                        "canonical_value_numeric": canonical,
                        "quality": quality,
                        "censoring": censoring,
                    },
                )
            )
    indexed.sort(key=lambda item: item[0])
    assert [position for position, _ in indexed] == list(range(len(indexed)))
    return [result for _, result in indexed]


def decode_variable(variable):
    variable = dict(variable)
    reasons = [None] * len(variable["times"])
    for index, reason in variable.pop("breaks"):
        reasons[index] = reason
    if isinstance(variable["qualities"], str):
        variable["qualities"] = [variable["qualities"]] * len(reasons)
    return {
        **variable,
        "observation_origins": decode_origins(variable["observation_origins"]),
        "gap_after": [reason is not None for reason in reasons],
        "gap_reasons": reasons,
    }


def observe_file(client: Any, filename: str, auth: str) -> dict[str, Any]:
    """Ingest one fixture and observe every persisted and public representation."""
    accepted = ingest_file(client, filename, auth)
    rows = _observed_rows(accepted["data_source_id"])
    spec = FILE_SPECS[filename]

    run_data_response = client.get(
        f"/api/runs/{spec['run_id']}/data?series_representation=acquisition-v2&max_points=10000",
        headers={"Authorization": auth},
    )
    if run_data_response.status_code != 200:
        raise RuntimeError(f"Run-data read failed for {filename}: {run_data_response.text}")
    comparison_response = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": [str(spec["run_id"])],
            "alignment": "relative",
            "max_points_per_series": 10000,
        },
        headers={"Authorization": auth},
    )
    if comparison_response.status_code != 200:
        raise RuntimeError(f"Comparison read failed for {filename}: {comparison_response.text}")

    # The numeric oracle excludes dynamic identities and separately tested companions.
    run_data = {
        key: value
        for key, value in run_data_response.json().items()
        if key
        not in {
            "catalog_fingerprint",
            "metric_definitions",
            "samples",
            "assay_results",
            "assay_censored_results",
            "sample_total",
            "assay_result_total",
            "assay_censored_total",
            "events",
            "phases",
        }
    }
    comparison = {
        key: value
        for key, value in comparison_response.json().items()
        if key
        not in {
            "fingerprint",
            "catalog_fingerprint",
            "events",
        }
    }
    comparison["request"] = {
        key: value
        for key, value in comparison["request"].items()
        if key
        not in {
            "expected_revisions",
            "expected_catalog_fingerprint",
        }
    }
    comparison["metrics"] = [
        {key: value for key, value in metric.items() if key != "measurement_category"}
        for metric in comparison["metrics"]
    ]
    run_data["variables"] = [decode_variable(variable) for variable in run_data["variables"]]
    for series in comparison["series"]:
        series["observation_origins"] = decode_origins(series["observation_origins"])
    return {
        **rows,
        "data_source_id": accepted["data_source_id"],
        "comparison": comparison,
        "run_data": run_data,
        "timezone": spec["timezone"],
    }


def main() -> None:
    """Regenerate expected.json through the shared production observation path."""
    from app.db.test_database import own_test_database, validate_test_database_environment
    from tests.unit_resolution_support import ingest_session

    config = validate_test_database_environment()
    os.environ["DATABASE_URL"] = config.database_url
    os.environ["AUTH_MODE"] = "jwt"
    os.environ.setdefault("JWT_SECRET", secrets.token_urlsafe(32))
    os.environ.setdefault("RATE_LIMIT_UPLOAD", "100/minute")

    with (
        own_test_database(config),
        tempfile.TemporaryDirectory(prefix="fermplot-value-fidelity-") as upload_dir,
    ):
        os.environ["UPLOAD_STORAGE_DIR"] = str(Path(upload_dir).resolve())

        from fastapi.testclient import TestClient

        from app.core.rate_limit import limiter
        from app.db.database import SessionLocal
        from app.db.seeds.runner import seed_metrics
        from app.main import app

        with SessionLocal() as db:
            seed_metrics(db)
        limiter.enabled = False
        with TestClient(app) as client:
            expected = {
                "files": {
                    filename: observe_file(client, filename, ingest_session())
                    for filename in FILE_SPECS
                },
                "format_version": 1,
            }

    (FIXTURE_DIR / "expected.json").write_text(
        _stable_json(expected) + "\n",
        encoding="utf-8",
    )
