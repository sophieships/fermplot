"""A corpus run's assays as an assay upload: derived from its CSV, ingested, restored."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.csv_processor import CSVProcessor
from app.core.digests import sha256_hex
from app.core.record_producers import unit_may_be_cut
from app.models.domain import DataSource, Run, UploadedFile, Workspace
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.metric_resolver import MetricResolver
from app.services.upload_storage import build_durable_upload_path

ASSAY_CSV_SUFFIX = ".assays.csv"
ASSAY_CSV_COLUMNS = (
    "sample_code",
    "sample_name",
    "sample_time_hours",
    "analyte",
    "value",
    "unit",
    "method",
)


@dataclass(frozen=True)
class CorpusAssayUpload:
    """Derived assay CSV and the original columns it carries."""

    content: bytes
    columns: frozenset[str]


def write_retained_bytes(destination: Path, content: bytes) -> None:
    """Replace a retained file through a temporary sibling, so it is never half written."""
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(destination)


def assay_csv_to_restore(
    db: Session,
    entry: dict[str, Any],
    csv_path: Path,
    truth_path: Path | None,
    retained_source_id: UUID,
    assay_source: DataSource | None,
    *,
    storage_root: Path,
) -> bytes | None:
    """Return the assay CSV to write back when its retained copy is missing or changed.

    Raises:
        RuntimeError: The entry no longer derives the bytes the assay source records.
    """
    if assay_source is None:
        return None
    retained = build_durable_upload_path(
        str(retained_source_id),
        assay_artifact_name(csv_path),
        storage_root=storage_root,
        create=False,
    )
    if retained.is_file() and sha256_hex(retained.read_bytes()) == assay_source.checksum:
        return None
    upload = derive_assay_csv(db, entry, csv_path, truth_path)
    if upload is None or sha256_hex(upload.content) != assay_source.checksum:
        raise RuntimeError(
            f"retained assays of {entry['corpus_run_key']} are damaged and no longer derive "
            "from the entry"
        )
    return upload.content


def derive_assay_csv(
    db: Session, entry: dict[str, Any], csv_path: Path, truth_path: Path | None
) -> CorpusAssayUpload | None:
    """Write the corpus CSV's assay columns as the assay upload of the same samples.

    A column that reports no unit stays a time-series channel only, because an assay
    upload refuses a result without a unit.

    Raises:
        RuntimeError: The CSV does not parse, or an assay column names no metric.
    """
    if truth_path is None:
        return None
    assay_columns = assay_metrics(json.loads(truth_path.read_text()))
    if not assay_columns:
        return None
    parsed = CSVProcessor(db=db, require_db=False).parse_to_raw(str(csv_path))
    if not parsed.get("success"):
        raise RuntimeError(f"assay parse failed for {csv_path.name}: {parsed.get('error')}")
    resolver = MetricResolver(db)
    analytes: dict[str, str] = {}
    for column in sorted(assay_columns):
        metric = resolver.resolve(column).metric
        if metric is None:
            raise RuntimeError(f"assay column {column!r} of {csv_path.name} names no metric")
        analytes[column] = metric.code
    run_name = entry["run_name"]
    rows = []
    columns = set()
    for record in parsed["raw_records"]:
        analyte = analytes.get(record["column_name"])
        if analyte is None or record["unit_raw"] is None or unit_may_be_cut(record["unit_raw"]):
            continue
        columns.add(record["column_name"])
        hours = float(record["time_hours"])
        rows.append(
            (
                f"{run_name}-T{hours:.2f}",
                f"{run_name} {hours:.2f} h",
                repr(hours),
                analyte,
                repr(record["value_numeric"]),
                record["unit_raw"],
                "synthetic_csv",
            )
        )
    if not rows:
        return None
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(ASSAY_CSV_COLUMNS)
    writer.writerows(rows)
    return CorpusAssayUpload(buffer.getvalue().encode(), frozenset(columns))


def assay_artifact_name(csv_path: Path) -> str:
    """Name the assay CSV retained beside a corpus CSV."""
    return f"{csv_path.stem}{ASSAY_CSV_SUFFIX}"


def ingest_assay_upload(
    db: Session,
    run: Run,
    entry: dict[str, Any],
    assay_csv: bytes,
    *,
    csv_path: Path,
    timezone_name: str,
    audit: AuditContext,
    workspace: Workspace,
    retained_source_id: UUID,
    storage_root: Path,
) -> None:
    """Ingest the run's assays as an assay upload: their own file, source and job."""
    retained = build_durable_upload_path(
        str(retained_source_id), assay_artifact_name(csv_path), storage_root=storage_root
    )
    write_retained_bytes(retained, assay_csv)
    uploaded = UploadedFile(
        id=uuid4(),
        workspace_id=workspace.id,
        filename=retained.name,
        file_path=f"{retained_source_id}/{retained.name}",
        file_size=len(assay_csv),
        status="processing",
    )
    source = DataSource(
        id=uuid4(),
        workspace_id=workspace.id,
        run_id=run.id,
        uploaded_file_id=uploaded.id,
        source_type="csv_upload",
        source_kind="assay",
        interpretation_timezone=timezone_name,
        source_name=f"{entry['run_name']} assays",
        checksum=sha256_hex(assay_csv),
        ingested_at=utc_now(),
        source_metadata={"synthetic": True},
    )
    db.add(uploaded)
    db.flush()
    db.add(source)
    db.flush()
    IngestionPipeline(db).run_assay(
        file_path=str(retained),
        data_source_id=str(source.id),
        run_id=str(run.id),
        timezone=timezone_name,
        actor=audit.actor_name,
        ctx=audit,
        workspace_id=workspace.id,
    )
    uploaded.status = "completed"


def assay_metrics(truth: dict[str, Any]) -> set[str]:
    """Return the assay columns a truth file declares."""
    for group in truth.get("series_groups", []):
        if group.get("name") == "assay":
            return set(group.get("metrics", []))
    return set()
