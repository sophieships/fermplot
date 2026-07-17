"""Load a generated synthetic corpus into a local FermPlot database."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    AssayResult,
    DataSource,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    UploadedFile,
    Workspace,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.metric_resolver import MetricResolver
from scripts.synth_data.models import SyntheticRunManifest
from scripts.workspace_cli import resolve_workspace


def main() -> None:
    """Load generated CSVs, run metadata, phases, samples, and assay results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--timezone", default="America/Los_Angeles")
    parser.add_argument("--actor", default="synthetic-corpus-loader")
    parser.add_argument(
        "--workspace",
        required=True,
        help="Target workspace UUID or slug",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--skip-metrics", action="store_true")
    args = parser.parse_args()

    manifest_path = args.manifest.resolve()
    entries = _read_manifest(manifest_path)
    if args.limit is not None:
        entries = entries[: args.limit]

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        workspace = resolve_workspace(db, args.workspace)
        if not args.skip_metrics:
            seed_metrics(db)
        for entry in entries:
            _load_entry(
                db,
                manifest_path.parent,
                entry,
                args.timezone,
                args.actor,
                workspace,
            )
        db.commit()
        print(f"loaded {len(entries)} synthetic runs")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _read_manifest(path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    with path.open() as handle:
        for line in handle:
            if not line.strip():
                continue
            # Validate on read so corpus/loader drift fails loudly here rather
            # than as a downstream KeyError; dump back to a dict so the
            # validated shape is exactly what the loader consumes.
            entries.append(SyntheticRunManifest.model_validate_json(line).model_dump())
    return entries


def _load_entry(
    db: Session,
    base_dir: Path,
    entry: dict[str, Any],
    timezone_name: str,
    actor: str,
    workspace: Workspace,
) -> None:
    csv_path = base_dir / entry["csv_path"]
    truth_path = base_dir / entry["truth_path"]
    checksum = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    existing = (
        db.query(DataSource)
        .filter(
            DataSource.workspace_id == workspace.id,
            DataSource.checksum == checksum,
            DataSource.source_name == entry["run_name"],
        )
        .first()
    )
    if existing is not None:
        return

    start_ts = datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(
        days=entry.get("run_start_day") or 0
    )
    run = Run(
        workspace_id=workspace.id,
        name=entry["run_name"],
        description=f"Synthetic {entry['organism']} process for {entry['product']}",
        status="completed",
        timezone=timezone_name,
        run_start_ts_utc=start_ts,
        run_metadata={
            "synthetic": True,
            "manifest_schema_version": entry.get("manifest_schema_version"),
            "campaign": entry.get("campaign"),
            "generator_revision": entry.get("generator_revision"),
            "program": entry.get("program"),
            "site": entry.get("site"),
            "scale_l": entry.get("scale_l"),
            "organism": entry.get("organism"),
            "product": entry.get("product"),
            "model_key": entry.get("model_key"),
            "operation_mode": entry.get("operation_mode"),
            "anomaly_profile": entry.get("anomaly_profile"),
            "seed": entry.get("seed"),
            "tags": entry.get("tags", []),
            "expected_demo_tags": entry.get("expected_demo_tags", []),
        },
    )
    db.add(run)
    db.flush()

    uploaded = UploadedFile(
        workspace_id=workspace.id,
        filename=csv_path.name,
        file_path=str(csv_path),
        file_size=csv_path.stat().st_size,
        status="processing",
        upload_metadata={"synthetic_truth_path": str(truth_path), "manifest": entry},
    )
    db.add(uploaded)
    db.flush()

    source = DataSource(
        workspace_id=workspace.id,
        run_id=run.id,
        uploaded_file_id=uploaded.id,
        source_type="csv_upload",
        source_name=entry["run_name"],
        checksum=checksum,
        ingested_at=datetime.now(timezone.utc),
        source_metadata={"synthetic": True, "manifest": entry},
    )
    db.add(source)
    db.flush()

    job = IngestionPipeline(db).run(
        file_path=str(csv_path),
        data_source_id=str(source.id),
        run_id=str(run.id),
        timezone=timezone_name,
        actor=actor,
        workspace_id=workspace.id,
    )
    uploaded.status = "completed" if job.status == "completed" else "failed"
    _create_events_and_phases(db, run, entry, timezone_name, start_ts, actor)
    _create_samples_and_assays(db, run, source, csv_path, truth_path, actor)


def _create_events_and_phases(
    db: Session,
    run: Run,
    entry: dict[str, Any],
    timezone_name: str,
    start_ts: datetime,
    actor: str,
) -> None:
    for event in entry.get("events", []):
        time_h = event.get("time_hours")
        db.add(
            RunEvent(
                run_id=run.id,
                event_type=event["event_type"],
                event_ts_utc=start_ts + timedelta(hours=float(time_h))
                if time_h is not None
                else None,
                time_source="synthetic",
                timezone=timezone_name,
                description=event.get("description"),
                event_metadata={"synthetic": True},
                created_by=actor,
            )
        )
    db.flush()

    for phase in entry.get("phases", []):
        db.add(
            ProcessPhase(
                run_id=run.id,
                phase_type=phase["phase_type"],
                start_time_hours=phase.get("start_time_hours"),
                end_time_hours=phase.get("end_time_hours"),
                description=f"Synthetic {phase['phase_type']} phase",
                phase_metadata={"synthetic": True},
            )
        )


def _create_samples_and_assays(
    db: Session,
    run: Run,
    source: DataSource,
    csv_path: Path,
    truth_path: Path,
    actor: str,
) -> None:
    truth = json.loads(truth_path.read_text())
    assay_metrics = _assay_metrics(truth)
    if not assay_metrics:
        return
    parsed = CSVProcessor(db=db, require_db=False).parse_to_raw(str(csv_path))
    if not parsed.get("success"):
        # The pipeline already parsed and ingested this CSV; a failure here means
        # the run would commit with measurements but no assays. Abort the load.
        raise RuntimeError(f"assay parse failed for {csv_path.name}: {parsed.get('error')}")
    resolver = MetricResolver(db)
    sample_by_time: dict[float, Sample] = {}
    for record in parsed["raw_records"]:
        if record["column_name"] not in assay_metrics:
            continue
        time_h = float(record["time_hours"])
        sample = sample_by_time.get(time_h)
        if sample is None:
            sample = Sample(
                run_id=run.id,
                data_source_id=source.id,
                sample_code=f"{run.name}-T{time_h:.2f}",
                sample_name=f"{run.name} {time_h:.2f} h",
                sample_time_hours=time_h,
                time_source="synthetic",
                source_type="csv_upload",
                sample_metadata={"synthetic": True, "created_by": actor},
            )
            db.add(sample)
            db.flush()
            sample_by_time[time_h] = sample
        metric = resolver.resolve(record["column_name"]).metric
        if metric is None:
            # Unresolved here means the corpus and seeded metric catalog drifted.
            print(f"warning: unresolved assay metric {record['column_name']!r} for run {run.name}")
            continue
        db.add(
            AssayResult(
                sample_id=sample.id,
                run_id=run.id,
                data_source_id=source.id,
                measurement_type_id=metric.id,
                value_numeric=record["value_numeric"],
                method="synthetic_csv",
                quality="good",
                result_metadata={"synthetic": True, "column_name": record["column_name"]},
            )
        )


def _assay_metrics(truth: dict[str, Any]) -> set[str]:
    for group in truth.get("series_groups", []):
        if group.get("name") == "assay":
            return set(group.get("metrics", []))
    return set()


if __name__ == "__main__":
    main()
