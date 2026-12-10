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

from psycopg import sql
from sqlalchemy import delete, func, select, text, update
from sqlalchemy import inspect as inspect_model
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_STR, canonical_bytes, sha256_hex
from app.db.engines import create_utc_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.db.test_database import TestDatabaseConfig, validate_test_database_environment
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Unit,
    UploadedFile,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateUnitPin
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.measurement_channels import CHUNK_POINTS, write_generation_channels
from app.services.scientific_rate_units import set_rate_unit
from tests.retained_execution_fixtures import attach_retained_source, retained_run

BACKEND = Path(__file__).resolve().parents[2]
METHODS = ("sample_mean:v1", "rate:v1")
METRIC_CODE = "glucose"
SAMPLING_SECONDS = 1
BAD_EVERY = 50
SUSPECT_EVERY = 20
NAN_EVERY = 100

_GAP = f"g.i % {NAN_EVERY} = 1"
_TIME = f"(:last_time + (g.i - :last_row) * {SAMPLING_SECONDS} / 3600.0)::float8"
_VALUE = "(5 + 4 * sin(g.i / 5000.0) + 0.05 * sin(g.i * 12.9898))"
_QUALITY = (
    f"CASE WHEN g.i % {BAD_EVERY} = 0 THEN 'bad' "
    f"WHEN g.i % {SUSPECT_EVERY} = 0 THEN 'suspect' ELSE 'good' END"
)
_CONDITION = f"CASE WHEN {_GAP} THEN 'nan' ELSE 'finite' END"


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


def _point_id(kind: str) -> str:
    return f"md5(:salt || ':{kind}:' || g.i)::uuid"


def _replicate(db, model, template_id, parameters, overrides) -> None:
    table = model.__table__
    names = [column.name for column in table.columns]
    unknown = sorted(set(overrides) - set(names))
    if unknown:
        raise ValueError(f"{table.name} has no column {unknown}")
    columns = ", ".join(f'"{name}"' for name in names)
    values = ", ".join(overrides.get(name, f't."{name}"') for name in names)
    db.execute(
        text(
            f"INSERT INTO {table.name} ({columns}) SELECT {values} FROM {table.name} AS t "
            "CROSS JOIN generate_series(CAST(:first AS integer), CAST(:last AS integer)) AS g(i) "
            "WHERE t.id = :template"
        ),
        {**parameters, "template": template_id},
    )


def _extend(db, job_id: UUID, points: int) -> None:
    first, last_time = db.execute(
        select(func.count(), func.max(MeasurementRaw.time_hours)).where(
            MeasurementRaw.job_id == job_id
        )
    ).one()
    if points < first:
        raise ValueError(f"A run holds at least the fixture's {first} points")
    raw = db.scalar(
        select(MeasurementRaw.id).where(
            MeasurementRaw.job_id == job_id, MeasurementRaw.row_index == 0
        )
    )
    normalized = db.scalar(
        select(MeasurementNormalized.id).where(MeasurementNormalized.raw_measurement_id == raw)
    )
    curated = db.scalar(
        select(Measurement.id).where(Measurement.normalized_measurement_id == normalized)
    )
    parameters = {
        "first": first,
        "last": points - 1,
        "salt": str(job_id),
        "last_row": first - 1,
        "last_time": last_time,
    }
    point = {"time_hours": _TIME, "value_condition": _CONDITION}
    _replicate(
        db,
        MeasurementRaw,
        raw,
        parameters,
        {
            **point,
            "id": _point_id("raw"),
            "row_index": "g.i",
            "value_numeric": f"CASE WHEN {_GAP} THEN NULL ELSE {_VALUE} END",
        },
    )
    _replicate(
        db,
        MeasurementNormalized,
        normalized,
        parameters,
        {
            **point,
            "id": _point_id("normalized"),
            "raw_measurement_id": _point_id("raw"),
            "value_numeric": f"CASE WHEN {_GAP} THEN NULL ELSE {_VALUE} END",
            "quality": _QUALITY,
        },
    )
    _replicate(
        db,
        Measurement,
        curated,
        parameters,
        {
            **point,
            "id": _point_id("curated"),
            "normalized_measurement_id": _point_id("normalized"),
            "observation_origin": "jsonb_set(t.observation_origin, '{row_index}', to_jsonb(g.i))",
            "metadata": (
                "jsonb_set(t.metadata, '{scientific_unit_review,normalized_id}', "
                f"to_jsonb({_point_id('normalized')}::text))"
            ),
            "value_numeric": f"CASE WHEN {_GAP} THEN 'NaN'::float8 ELSE {_VALUE} END",
            "quality": _QUALITY,
        },
    )


def _columns(model):
    return [getattr(model, attribute.key) for attribute in inspect_model(model).column_attrs]


def _write_channels(db, job_id: UUID, segment_id: UUID, points: int) -> int:
    scope = (
        MeasurementChannel.ingestion_job_id == job_id,
        MeasurementChannel.acquisition_source_segment_id == segment_id,
    )
    db.execute(delete(MeasurementChannel).where(*scope))
    row_index = Measurement.observation_origin["row_index"].as_integer()
    # The writer numbers its chunks from zero on every call. Writing one chunk's rows per
    # call, last chunk first, frees chunk zero for the next call and bounds seed memory to
    # one chunk instead of every point.
    for chunk_no in reversed(range(math.ceil(points / CHUNK_POINTS))):
        window = (
            Measurement.ingestion_job_id == job_id,
            Measurement.acquisition_source_segment_id == segment_id,
            row_index >= chunk_no * CHUNK_POINTS,
            row_index < (chunk_no + 1) * CHUNK_POINTS,
        )
        curated = db.execute(select(*_columns(Measurement)).where(*window)).all()
        normalized = db.execute(
            select(*_columns(MeasurementNormalized))
            .join(Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id)
            .where(*window)
        ).all()
        write_generation_channels(db, job_id, curated, normalized)
        db.execute(
            update(MeasurementChannel)
            .where(*scope, MeasurementChannel.chunk_no == 0)
            .values(chunk_no=chunk_no)
        )
    return db.scalar(select(func.count()).select_from(MeasurementChannel).where(*scope))


def _write_source(db, run_id: UUID, job_id: UUID, path: Path) -> int:
    statement = sql.SQL(
        'COPY (SELECT time_hours AS "Time (h)", value_numeric AS "Glucose (g/L)" '
        "FROM measurements_raw WHERE job_id = {} ORDER BY row_index) "
        "TO STDOUT WITH (FORMAT csv, HEADER)"
    ).format(sql.Literal(str(job_id)))
    cursor = db.connection().connection.cursor()
    with path.open("wb") as handle, cursor.copy(statement) as copy:
        for block in copy:
            handle.write(block)
    content = path.read_bytes()
    source = db.scalar(select(DataSource).where(DataSource.run_id == run_id))
    source.checksum = sha256_hex(content)
    db.get(UploadedFile, source.uploaded_file_id).file_size = len(content)
    return len(content)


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
            job_id, segment_id = db.execute(
                select(Measurement.ingestion_job_id, Measurement.acquisition_source_segment_id)
                .where(Measurement.run_id == run.id)
                .limit(1)
            ).one()
            assert job_id is not None and segment_id is not None
            _extend(db, job_id, points)
            channel_rows = _write_channels(db, job_id, segment_id, points)
            source_bytes = _write_source(db, run.id, job_id, path)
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
