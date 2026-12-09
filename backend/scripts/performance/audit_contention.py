"""Measure concurrent production ingestion and audit appends on a disposable database."""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import psycopg
from sqlalchemy import Engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.engines import create_utc_engine
from app.db.routing_guard import without_libpq_routing_environment
from app.db.seeds.runner import seed_metrics
from app.db.test_database import (
    validate_test_database_environment,
)
from app.db.worker_diagnostics import collect_worker_diagnostics
from app.models.domain import DataSource, IngestionJob, Run, UploadedFile, Workspace
from app.services.initiating_authority import host_operator
from app.workers.engine import create_worker_engine
from app.workers.ingestion import enqueue_ingestion_job, ingestion_loop


def _summary(values: list[float]) -> dict[str, float | int]:
    ordered = sorted(values)
    return {
        "count": len(values),
        "sum": sum(values),
        "median": statistics.median(values),
        "p95": ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)],
        "max": max(values),
    }


def _seed_sources(engine, directory: Path, *, rows: int, writers: int) -> list[UUID]:
    workspace_id = uuid4()
    content = "Time (h),Glucose (g/L),OD 600,pH\n" + "".join(
        f"{index / 60:.8f},13.0,0.10,7.0\n" for index in range(rows)
    )
    with Session(engine) as db:
        if db.query(IngestionJob).filter(IngestionJob.status.in_(["pending", "running"])).count():
            raise RuntimeError("Benchmark requires a database with no active ingestion jobs")
        db.add(
            Workspace(id=workspace_id, slug=f"audit-bench-{workspace_id}", name="Audit benchmark")
        )
        db.flush()
        jobs = []
        for index in range(writers):
            file_path = directory / f"source-{index}.csv"
            file_path.write_text(content)
            run = Run(workspace_id=workspace_id, name=f"Audit benchmark {index}", timezone="UTC")
            upload = UploadedFile(
                workspace_id=workspace_id,
                filename=file_path.name,
                file_path=str(file_path),
                file_size=file_path.stat().st_size,
                status="processing",
            )
            db.add_all([run, upload])
            db.flush()
            source = DataSource(
                workspace_id=workspace_id,
                run_id=run.id,
                uploaded_file_id=upload.id,
                source_type="csv_upload",
                source_kind="timeseries",
                source_name=file_path.name,
                checksum=sha256_hex(content.encode()),
            )
            db.add(source)
            db.flush()
            job = enqueue_ingestion_job(
                db,
                host_operator("audit-benchmark", workspace_id),
                file_path=str(file_path),
                data_source_id=str(source.id),
                run_id=str(run.id),
                timezone_name="UTC",
                actor="audit-benchmark",
            )
            jobs.append(job.id)
        db.commit()
        return jobs


def _footprint(engine) -> dict[str, object]:
    with engine.connect() as connection:
        database_bytes = connection.exec_driver_sql(
            "SELECT pg_database_size(current_database())"
        ).scalar_one()
        relations = connection.exec_driver_sql(
            "SELECT relname, pg_total_relation_size(oid) FROM pg_class "
            "WHERE oid IN ('measurements_raw'::regclass, 'measurements_normalized'::regclass, "
            "'measurements'::regclass)"
        ).all()
        audit_bytes = connection.exec_driver_sql(
            "SELECT SUM(pg_total_relation_size(relid)) "
            "FROM pg_partition_tree('audit_logs') WHERE isleaf"
        ).scalar_one()
    return {
        "database_bytes": database_bytes,
        "table_and_index_bytes": dict(relations) | {"audit_logs_partitions": int(audit_bytes)},
    }


def measure_scenario(database_url: str, *, rows: int, writers: int) -> dict[str, object]:
    """Time a simultaneous batch of real ingestion attempts and audit INSERTs."""
    engine = create_worker_engine(database_url)
    append_seconds: list[float] = []
    measured = threading.Lock()
    stopped = threading.Event()
    ready = threading.Barrier(writers)

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO AUDIT_LOGS "):
            context.audit_benchmark_started = time.perf_counter()

    def after_execute(conn, cursor, statement, parameters, context, executemany):
        started = getattr(context, "audit_benchmark_started", None)
        if started is not None:
            with measured:
                append_seconds.append(time.perf_counter() - started)

    def ingest():
        loop = ingestion_loop(engine)
        ready.wait(timeout=30)
        started = time.perf_counter()
        claimed = loop.run_once()
        elapsed = time.perf_counter() - started
        if not claimed:
            raise RuntimeError("Benchmark worker claimed no generation")
        return elapsed

    def sample_waiters():
        url = make_url(database_url).set(drivername="postgresql")
        dsn = url.render_as_string(hide_password=False)
        samples = []
        with psycopg.connect(dsn) as connection:
            connection.read_only = True
            while not stopped.is_set():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('statement_timeout', '5000', true)")
                    report = collect_worker_diagnostics(cursor, warning_seconds=1800)
                    signals = report["signals"]
                    count = (
                        signals.get("blocked_audit_inserts") if isinstance(signals, dict) else None
                    )
                    if not isinstance(count, int):
                        raise RuntimeError(
                            "Worker diagnostics did not report blocked_audit_inserts"
                        )
                    samples.append(count)
                connection.rollback()
                stopped.wait(0.025)
        return samples

    try:
        with TemporaryDirectory(prefix="fermplot-audit-benchmark-") as temporary:
            before = _footprint(engine)
            job_ids = _seed_sources(engine, Path(temporary), rows=rows, writers=writers)
            # Each attempt opens its own engine, so the timing listens on every engine.
            event.listen(Engine, "before_cursor_execute", before_execute)
            event.listen(Engine, "after_cursor_execute", after_execute)
            with ThreadPoolExecutor(max_workers=writers + 1) as executor:
                sampler = executor.submit(sample_waiters)
                started = time.perf_counter()
                attempts = [executor.submit(ingest) for _ in range(writers)]
                try:
                    durations = [future.result(timeout=120) for future in attempts]
                    wall_seconds = time.perf_counter() - started
                finally:
                    stopped.set()
                    event.remove(Engine, "before_cursor_execute", before_execute)
                    event.remove(Engine, "after_cursor_execute", after_execute)
                samples = sampler.result(timeout=10)
            with Session(engine) as db:
                generations = []
                for job_id in job_ids:
                    generation = db.get(IngestionJob, job_id)
                    if generation is None:
                        raise RuntimeError(f"Benchmark ingestion job {job_id} is missing")
                    generations.append(generation)
            if any(generation.status != "completed" for generation in generations):
                raise RuntimeError("Benchmark ingestion did not complete")
            curated = 0
            for generation in generations:
                if generation.step_details is None:
                    raise RuntimeError(
                        f"Benchmark ingestion job {generation.id} has no step_details"
                    )
                curated += generation.step_details["curate"]["rows_curated"]
            if curated != rows * writers * 3:
                raise RuntimeError("Benchmark did not curate every expected measurement")
            return {
                "footprint_before": before,
                "footprint_after": _footprint(engine),
                "source_rows_per_writer": rows,
                "writers": writers,
                "curated_measurements": curated,
                "wall_seconds": wall_seconds,
                "measurements_per_second": curated / wall_seconds,
                "attempt_seconds": _summary(durations),
                "audit_insert_seconds": _summary(append_seconds),
                "audit_insert_fraction_of_attempt_time": sum(append_seconds) / sum(durations),
                "audit_wait_samples": len(samples),
                "samples_with_blocked_audit_insert": sum(value > 0 for value in samples),
                "max_simultaneous_blocked_audit_inserts": max(samples, default=0),
            }
    finally:
        engine.dispose()


def main() -> int:
    """Run bounded concurrency scenarios only against explicit guarded test DSNs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[1000, 10000])
    parser.add_argument("--writers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if any(rows < 1 or rows > 10000 for rows in args.rows):
        parser.error("rows must be between 1 and 10000")
    if any(writers < 1 or writers > 4 for writers in args.writers):
        parser.error("writers must be between 1 and 4")
    config = validate_test_database_environment()
    logging.basicConfig(level=logging.ERROR)
    with without_libpq_routing_environment():
        engine = create_utc_engine(config.database_url)
        try:
            with Session(engine) as db, redirect_stdout(sys.stderr):
                seed_metrics(db)
            with engine.connect() as connection:
                postgres_version = connection.exec_driver_sql("SELECT version()").scalar_one()
        finally:
            engine.dispose()
        results = [
            measure_scenario(config.database_url, rows=rows, writers=writers)
            for rows in args.rows
            for writers in args.writers
        ]
    report = json.dumps(
        {
            "report_version": 1,
            "captured_at_utc": datetime.now(UTC).isoformat(),
            "client_platform": platform.platform(),
            "client_cpu_count": os.cpu_count(),
            "postgres_version": postgres_version,
            "measurement": "production ingestion in threads with independent database sessions",
            "audit_sampling_interval_seconds": 0.025,
            "database_target_included": False,
            "results": results,
        },
        indent=2,
        sort_keys=True,
    )
    if args.output is None:
        print(report)
    else:
        args.output.write_text(report + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
