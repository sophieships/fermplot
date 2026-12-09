"""Measure what one inline response preview costs, by input size, on a disposable database."""

from __future__ import annotations

import argparse
import gc
import multiprocessing
import os
import platform
import statistics
import time
import tracemalloc
from concurrent.futures import ProcessPoolExecutor
from dataclasses import astuple
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Required, TypedDict
from uuid import UUID

from pydantic import JsonValue

from app.core.digests import ASCII_COMPACT_STR, canonical_bytes
from app.db.database import engine as application_engine
from app.db.engines import create_utc_engine
from app.db.routing_guard import without_libpq_routing_environment
from app.db.test_database import validate_test_database_environment
from app.services.retained_execution import PREVIEW_ROW_LIMIT, prepare_scalar_preview
from scripts.performance.preview_seed import (
    BAD_EVERY,
    METHODS,
    METRIC_CODE,
    NAN_EVERY,
    SAMPLING_SECONDS,
    SUSPECT_EVERY,
    PreviewCatalogue,
    PreviewSeed,
    migrate,
    rss_high_water,
    seed_catalogue,
    seed_run,
)

SIZES = (365, 20_000, 200_000, 1_000_000)


class _SeedFailure(TypedDict):
    error: str


class _AllocationPeaks(TypedDict):
    calls: list[int]
    max: int


class _PreviewMeasurement(TypedDict, total=False):
    status: Required[str]
    selected_count: int
    resolver_exclusions: dict[str, int]
    outcome: str
    value: float | None
    accounting: dict[str, JsonValue]
    error: str
    timed_calls_completed: int
    calculation: dict[str, JsonValue]
    warmup_calls: int
    timed_calls: int
    wall_seconds: dict[str, float]
    tracemalloc_peak_bytes: _AllocationPeaks
    rss_high_water_before_bytes: int
    rss_high_water_after_bytes: int
    rss_high_water_delta_bytes: int


class _BenchmarkResult(_PreviewMeasurement):
    points: int
    method: str
    seed: PreviewSeed | _SeedFailure


class _InlineGuard:
    def register_backend(self, connection) -> None:
        pass

    def clear_backend(self) -> None:
        pass

    def check_active(self) -> None:
        pass


def _line(value) -> str:
    return canonical_bytes(value, ASCII_COMPACT_STR).decode()


def _seed(points: int, root: Path) -> PreviewSeed | _SeedFailure:
    try:
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            return pool.submit(seed_run, points, str(root)).result()
    except Exception as exc:  # noqa: BLE001 - a size the seed cannot reach is reported, never skipped
        return {"error": f"{type(exc).__name__}: {exc}"}


def _traced_peak(call) -> int:
    gc.collect()
    tracemalloc.start()
    try:
        call()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def _measure(
    engine, catalogue: PreviewCatalogue, method: str, run_id: UUID, points: int, root: Path, args
) -> _PreviewMeasurement:
    spec = catalogue.specs[method]

    def call():
        context, _sources = prepare_scalar_preview(
            engine,
            catalogue.actor,
            run_id,
            spec,
            _InlineGuard(),
            catalogue_plan=catalogue.plan,
            storage_root=root,
            deadline_monotonic=time.monotonic() + args.deadline_seconds,
        )
        return context

    seconds: list[float] = []
    gc.collect()
    before = rss_high_water()
    try:
        context = call()
        observed = {
            "selected_count": context.selected_count,
            "resolver_exclusions": dict(context.resolver_exclusions),
            "outcome": context.result.outcome,
            "value": context.result.value,
            "accounting": context.result.accounting.model_dump(mode="json"),
        }
        if context.selected_count != points:
            return {"status": "count_mismatch", **observed}
        if context.result.outcome != "value":
            return {"status": "no_value", **observed}
        for _ in range(args.warmups - 1):
            call()
        for _ in range(args.calls):
            started = time.perf_counter()
            call()
            seconds.append(time.perf_counter() - started)
        after = rss_high_water()
        peaks = [_traced_peak(call) for _ in range(args.traced_calls)]
    except Exception as exc:  # noqa: BLE001 - a size the preview cannot reach is reported, never skipped
        message = str(exc).splitlines()[0] if str(exc) else ""
        return {
            "status": "preview_failed",
            "error": f"{type(exc).__name__}: {message}",
            "timed_calls_completed": len(seconds),
        }
    ordered = sorted(seconds)
    return {
        "status": "measured",
        **observed,
        "calculation": spec.calculation.model_dump(mode="json"),
        "warmup_calls": args.warmups,
        "timed_calls": args.calls,
        "wall_seconds": {
            "p50": statistics.median(ordered),
            "p95": ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)],
            "max": ordered[-1],
            "min": ordered[0],
        },
        "tracemalloc_peak_bytes": {"calls": peaks, "max": max(peaks)},
        "rss_high_water_before_bytes": before,
        "rss_high_water_after_bytes": after,
        "rss_high_water_delta_bytes": after - before,
    }


def _table(results: list[_BenchmarkResult]) -> str:
    mebibyte = 1024**2
    lines = [
        (
            f"{'points':>9}  {'method':<15} {'status':<15} {'p50 s':>8} {'p95 s':>8} "
            f"{'max s':>8} {'py peak MiB':>11} {'RSS delta MiB':>13}"
        )
    ]
    for result in results:
        wall = result.get("wall_seconds")
        if wall is None:
            numbers = f"{'-':>8} {'-':>8} {'-':>8} {'-':>11} {'-':>13}"
        else:
            numbers = (
                f"{wall['p50']:>8.3f} {wall['p95']:>8.3f} {wall['max']:>8.3f} "
                f"{result['tracemalloc_peak_bytes']['max'] / mebibyte:>11.1f} "
                f"{result['rss_high_water_delta_bytes'] / mebibyte:>13.1f}"
            )
        label = f"{result['points']:>9}  {result['method']:<15} {result['status']:<15}"
        lines.append(f"{label} {numbers}")
    return "\n".join(lines)


def main() -> int:
    """Seed each size in a child process, then time its previews in this one."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--points", type=int, nargs="+", default=list(SIZES))
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--calls", type=int, default=20)
    parser.add_argument("--traced-calls", type=int, default=3)
    parser.add_argument("--deadline-seconds", type=float, default=600)
    args = parser.parse_args()
    if min(args.points) < 1 or args.warmups < 1 or args.calls < 1 or args.traced_calls < 1:
        parser.error("points and every call count must be positive")
    config = validate_test_database_environment()
    imported = application_engine.url
    imported_target = ((imported.host or "").casefold(), imported.port or 5432, imported.database)
    if imported_target != astuple(config.target):
        parser.error("DATABASE_URL must name the guarded test database; run the make target")
    os.environ.update(ENV="development", AUTH_MODE="disabled")
    results = []
    with (
        without_libpq_routing_environment(),
        TemporaryDirectory(prefix="fermplot-preview-cost-") as temporary,
    ):
        root = Path(temporary).resolve()
        migrate(config)
        engine = create_utc_engine(config.database_url)
        try:
            catalogue = seed_catalogue(engine)
            with engine.connect() as connection:
                postgres_version = connection.exec_driver_sql("SELECT version()").scalar_one()
            print(
                _line(
                    {
                        "benchmark": "preview_cost",
                        "captured_at_utc": datetime.now(UTC).isoformat(),
                        "client_platform": platform.platform(),
                        "client_cpu_count": os.cpu_count(),
                        "python": platform.python_version(),
                        "postgres_version": postgres_version,
                        "preview_row_limit": PREVIEW_ROW_LIMIT,
                        "deadline_seconds": args.deadline_seconds,
                        "seed": {
                            "metric": METRIC_CODE,
                            "sampling_seconds": SAMPLING_SECONDS,
                            "bad_every": BAD_EVERY,
                            "suspect_every": SUSPECT_EVERY,
                            "nan_every": NAN_EVERY,
                        },
                        "rss_high_water_before_first_preview_bytes": rss_high_water(),
                    }
                ),
                flush=True,
            )
            for points in sorted(set(args.points)):
                seeded = _seed(points, root)
                for method in args.methods:
                    if "error" in seeded:
                        measurement = _PreviewMeasurement(status="seed_failed")
                    else:
                        measurement = _measure(
                            engine, catalogue, method, UUID(seeded["run_id"]), points, root, args
                        )
                    result = _BenchmarkResult(
                        points=points, method=method, seed=seeded, **measurement
                    )
                    print(_line(result), flush=True)
                    results.append(result)
        finally:
            engine.dispose()
    print(_table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
