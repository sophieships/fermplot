"""Seed the reviewed catalogue and the runs of chosen sizes the preview cost benchmark reads."""

from __future__ import annotations

import math
import resource
import subprocess
import sys
import time
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_STR, canonical_bytes, sha256_hex
from app.db.engines import create_utc_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.db.test_database import TestDatabaseConfig, validate_test_database_environment
from app.models.domain import (
    DataSource,
    MeasurementChannel,
    MeasurementType,
    Unit,
    UploadedFile,
    ValueCondition,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateUnitPin
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.measurement_channels import (
    CHUNK_POINTS,
    ChannelPoint,
    write_generation_channels,
)
from app.services.scientific_rate_units import set_rate_unit
from tests.retained_execution_fixtures import attach_retained_source, retained_run

BACKEND = Path(__file__).resolve().parents[2]
METHODS = ("sample_mean:v1", "rate:v1")
METRIC_CODE = "glucose"
SAMPLING_SECONDS = 1
BAD_EVERY = 50
SUSPECT_EVERY = 20
NAN_EVERY = 100


@dataclass(frozen=True)
class PreviewCatalogue:
    """The caller, reviewed plan and one spec per method that every preview is evaluated with."""

    actor: Principal
    plan: PilotCataloguePlan
    specs: dict[str, ScientificSpecV1]


def rss_high_water() -> int:
    """Return this process's peak resident set size in bytes."""
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used if sys.platform == "darwin" else used * 1024


def migrate(config: TestDatabaseConfig) -> None:
    """Bring the freshly reset test database to head with its role and metric catalogue."""
    for command in (
        ["alembic", "upgrade", "head"],
        ["app.db.app_role"],
        ["app.db.seeds.runner", "metrics"],
    ):
        subprocess.run(
            [sys.executable, "-m", *command],
            cwd=BACKEND,
            env=config.child_environment(),
            stdout=sys.stderr,
            check=True,
            timeout=600,
        )


def seed_catalogue(engine) -> PreviewCatalogue:
    """Review the metric, pin an inverse-hour rate output and return what previews need."""
    with Session(engine) as db, redirect_stdout(sys.stderr):
        seed_development(db)
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == METRIC_CODE))
        if metric is None:
            raise RuntimeError(f"Benchmark catalogue is missing metric {METRIC_CODE}")
        metric.is_reviewed = True
        metric.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
        inverse_hour = Unit(
            id=uuid4(),
            symbol="bench_inverse_hour",
            name="Benchmark inverse native hour",
            unit_type="test_rate",
        )
        db.add(inverse_hour)
        db.flush()
        pin = RateUnitPin(output_unit_id=inverse_hour.id, numerator_unit_id=None)
        set_rate_unit(db, pin, operator="Preview cost benchmark", rationale="Synthetic log rate")
        digest = catalogue_snapshot(*load_bounded_catalogue(db))["catalogue_digest"]
        metric_id, unit_id, rate_unit_id = metric.id, metric.default_unit_id, inverse_hour.id
        db.commit()
    plan = PilotCataloguePlan.model_validate_json(
        canonical_bytes(
            {
                "schema_version": 2,
                "expected_catalogue_digest": digest,
                "reviewer": "Preview cost benchmark",
                "reviewed_at": datetime.now(UTC).isoformat(),
                "metrics": [
                    {
                        "metric_id": metric_id,
                        "canonical_unit_id": unit_id,
                        "absent_unit": "withhold",
                        "source_unit_ids": [unit_id],
                        "rationale": "Synthetic benchmark identity",
                        "conversions": [],
                        "rate_approvals": [
                            {
                                "fit": "log_linear",
                                "input_basis": {"unit_id": unit_id},
                                "output_unit_id": rate_unit_id,
                                "rationale": "Synthetic ratio-scale basis",
                            }
                        ],
                    }
                ],
                "rate_units": [pin.model_dump(mode="json")],
            },
            ASCII_COMPACT_STR,
        )
    )
    source = {"metric_id": metric_id, "source_kind": "measurements"}
    specs = {
        "sample_mean:v1": ScientificSpecV1.model_validate(
            {
                "input": source,
                "calculation": {"method": "sample_mean:v1"},
                "output": {"unit_id": unit_id},
            }
        ),
        "rate:v1": ScientificSpecV1.model_validate(
            {
                "input": source,
                "calculation": {
                    "method": "rate:v1",
                    "parameters": {"fit": "log_linear", "input_basis": {"unit_id": unit_id}},
                },
                "output": {"unit_id": rate_unit_id},
            }
        ),
    }
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Preview cost benchmark",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    return PreviewCatalogue(actor=actor, plan=plan, specs=specs)


def _synthetic_point(
    template: MeasurementChannel,
    row_index: int,
    *,
    last_row: int,
    last_time: float,
    review: dict[str, object] | None,
) -> ChannelPoint:
    gap = row_index % NAN_EVERY == 1
    time_hours = last_time + (row_index - last_row) * SAMPLING_SECONDS / 3600.0
    value = (
        float("nan")
        if gap
        else 5.0 + 4.0 * math.sin(row_index / 5000.0) + 0.05 * math.sin(row_index * 12.9898)
    )
    quality = (
        "bad"
        if row_index % BAD_EVERY == 0
        else "suspect"
        if row_index % SUSPECT_EVERY == 0
        else "good"
    )
    condition = ValueCondition.NAN.value if gap else ValueCondition.FINITE.value
    return ChannelPoint(
        workspace_id=template.workspace_id,
        run_id=template.run_id,
        data_source_id=template.data_source_id,
        acquisition_id=template.acquisition_id,
        acquisition_source_segment_id=template.acquisition_source_segment_id,
        row_index=row_index,
        column_name=template.column_name,
        measurement_type_id=template.measurement_type_id,
        measurement_type_version=template.measurement_type_version,
        variable_name=template.variable_name,
        variable_display_name=template.variable_display_name,
        unit_symbol=template.unit_symbol,
        unit_id=template.unit_id,
        source_unit_id=template.source_unit_id,
        unit_resolution=template.unit_resolution,
        unit_evidence=template.unit_evidence,
        metric_mapping_id=template.metric_mapping_id,
        time_hours=time_hours,
        ts_utc=None,
        time_source=template.time_source,
        timezone=template.timezone,
        value_numeric=value,
        original_value=None if gap else value,
        value_condition=condition,
        quality=quality,
        unit_review=review,
    )


def _seed_channels_and_source(
    db: Session, run_id: UUID, template: MeasurementChannel, points: int, path: Path
) -> tuple[int, int]:
    first = template.point_count
    if points < first:
        raise ValueError(f"A run holds at least the fixture's {first} points")
    job_id = template.ingestion_job_id
    segment_id = template.acquisition_source_segment_id
    last_row = first - 1
    last_time = template.last_time_hours
    existing_times = list(template.time_hours)
    existing_values = list(template.value)
    existing_rows = list(template.row_index)
    review_group = ((template.unit_review or {}).get("groups") or [None])[0]
    review = (
        {
            "schema_version": 1,
            **{
                key: value
                for key, value in review_group.items()
                if key not in {"rows", "manifest_digests"}
            },
            "manifest_digest": review_group["manifest_digests"][0],
        }
        if review_group is not None
        else None
    )
    scope = (
        MeasurementChannel.ingestion_job_id == job_id,
        MeasurementChannel.acquisition_source_segment_id == segment_id,
    )
    db.execute(delete(MeasurementChannel).where(*scope))
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("Time (h),Glucose (g/L)\n")
        for chunk_no in range(math.ceil(points / CHUNK_POINTS)):
            start = chunk_no * CHUNK_POINTS
            end = min(points, (chunk_no + 1) * CHUNK_POINTS)
            chunk_points: list[ChannelPoint] = []
            for row_index in range(start, end):
                if row_index < first:
                    time_hours = existing_times[row_index]
                    value = existing_values[row_index]
                    point = ChannelPoint(
                        workspace_id=template.workspace_id,
                        run_id=template.run_id,
                        data_source_id=template.data_source_id,
                        acquisition_id=template.acquisition_id,
                        acquisition_source_segment_id=template.acquisition_source_segment_id,
                        row_index=existing_rows[row_index],
                        column_name=template.column_name,
                        measurement_type_id=template.measurement_type_id,
                        measurement_type_version=template.measurement_type_version,
                        variable_name=template.variable_name,
                        variable_display_name=template.variable_display_name,
                        unit_symbol=template.unit_symbol,
                        unit_id=template.unit_id,
                        source_unit_id=template.source_unit_id,
                        unit_resolution=template.unit_resolution,
                        unit_evidence=template.unit_evidence,
                        metric_mapping_id=template.metric_mapping_id,
                        time_hours=time_hours,
                        ts_utc=None,
                        time_source=template.time_source,
                        timezone=template.timezone,
                        value_numeric=value,
                        original_value=value,
                        value_condition=ValueCondition.FINITE.value,
                        quality="good",
                        unit_review=review,
                    )
                else:
                    point = _synthetic_point(
                        template,
                        row_index,
                        last_row=last_row,
                        last_time=last_time,
                        review=review,
                    )
                chunk_points.append(point)
                value_text = (
                    ""
                    if point.value_numeric is None or math.isnan(point.value_numeric)
                    else repr(point.value_numeric)
                )
                handle.write(f"{point.time_hours!r},{value_text}\n")
            write_generation_channels(db, job_id, chunk_points)
            if chunk_no != 0:
                db.execute(
                    update(MeasurementChannel)
                    .where(*scope, MeasurementChannel.chunk_no == 0)
                    .values(chunk_no=chunk_no)
                )
    content = path.read_bytes()
    source = db.scalars(select(DataSource).where(DataSource.run_id == run_id)).one()
    source.checksum = sha256_hex(content)
    assert source.uploaded_file_id is not None
    db.get_one(UploadedFile, source.uploaded_file_id).file_size = len(content)
    channel_rows = db.scalar(select(func.count()).select_from(MeasurementChannel).where(*scope))
    return int(channel_rows or 0), len(content)


class PreviewSeed(TypedDict):
    """The run identity and measurements from the seed process."""

    run_id: str
    channel_rows: int
    source_bytes: int
    seed_seconds: float
    seed_process_rss_high_water_bytes: int


def seed_run(points: int, root: str) -> PreviewSeed:
    """Seed one run whose metric holds ``points`` points in one channel, and its source file."""
    started = time.perf_counter()
    config = validate_test_database_environment()
    engine = create_utc_engine(config.database_url)
    try:
        with Session(engine) as db:
            metric = db.scalar(select(MeasurementType).where(MeasurementType.code == METRIC_CODE))
            run = retained_run(db, metric, name=f"Preview cost {points}")
            path = attach_retained_source(db, run, Path(root), quota=False)
            template = db.scalar(
                select(MeasurementChannel)
                .where(MeasurementChannel.run_id == run.id)
                .order_by(MeasurementChannel.chunk_no)
                .limit(1)
            )
            assert template is not None
            channel_rows, source_bytes = _seed_channels_and_source(
                db, run.id, template, points, path
            )
            run_id = run.id
            db.commit()
    finally:
        engine.dispose()
    return {
        "run_id": str(run_id),
        "channel_rows": channel_rows,
        "source_bytes": source_bytes,
        "seed_seconds": time.perf_counter() - started,
        "seed_process_rss_high_water_bytes": rss_high_water(),
    }
