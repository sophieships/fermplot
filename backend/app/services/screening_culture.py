"""Create culture runs and write screening observations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.commands import versioned_etag
from app.core.run_status import RunStatus
from app.models.domain import (
    AcquisitionSourceSegment,
    DataSource,
    MeasurementType,
    Run,
    RunExecutionKind,
    Sample,
    ScreeningImportBatch,
    ScreeningImportItem,
)
from app.schemas.auth import Principal
from app.services.acquisitions import ensure_source_segment
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.experiment_membership import bind_executions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.screening_csv import ScreeningManifest, ScreeningMapping, ScreeningRow
from app.services.screening_imports import culture_placement
from app.services.unit_resolution import UnitResolver


@dataclass(frozen=True)
class PublicationInputs:
    """The revalidated file, mapping and targets one publication is allowed to write."""

    manifest: ScreeningManifest
    mapping: ScreeningMapping
    items: dict[int, ScreeningImportItem]
    actor: Principal

    @property
    def rows(self) -> tuple[ScreeningRow, ...]:
        """Return the admitted rows in source order."""
        return self.manifest.rows


def create_screening_data_source(
    db: Session,
    batch: ScreeningImportBatch,
    *,
    run_id: UUID,
    mapping: ScreeningMapping,
    relative_frame: bool,
) -> DataSource:
    """Create the published culture source for a screening batch."""
    source = DataSource(
        id=uuid4(),
        workspace_id=batch.workspace_id,
        run_id=run_id,
        uploaded_file_id=batch.uploaded_file_id,
        source_type="screening_import",
        source_kind="assay",
        interpretation_timezone=mapping.timezone,
        parser_version=batch.parser_version,
        origin_provenance="relative_frame" if relative_frame else None,
        source_name=f"screening:{batch.id}",
        checksum=batch.file_sha256,
        ingested_at=datetime.now(timezone.utc),
        source_metadata={
            "screening_batch_id": str(batch.id),
            "mode": batch.mode,
            "mapping_digest": batch.mapping_digest,
        },
    )
    db.add(source)
    db.flush()
    return source


def well_placement(row: ScreeningRow, kind: str) -> dict:
    """Build the screening well placement metadata."""
    return {
        "schema_version": 1,
        "kind": kind,
        "plate_key": row.plate_key,
        "well": row.well,
    }


def write_observations(
    db: Session,
    *,
    batch: ScreeningImportBatch,
    ctx: AuditContext,
    row: ScreeningRow,
    sample: Sample,
    source: DataSource,
    segment: AcquisitionSourceSegment,
    mapping: ScreeningMapping,
    resolver: UnitResolver,
    unit_fingerprints: dict[str, str],
    metrics: dict[UUID, MeasurementType],
) -> None:
    """Write assay results for one screening row."""
    for observation in row.observations:
        create_assay_result(
            db,
            ctx=ctx,
            workspace_id=batch.workspace_id,
            sample=sample,
            metric=metrics[observation.measurement_type_id],
            unit=resolver.by_id(observation.unit_id),
            resolver=resolver,
            catalogue_fingerprint=unit_fingerprints[str(observation.measurement_type_id)],
            value_numeric=observation.value,
            method=mapping.method,
            quality=mapping.quality,
            result_metadata={
                "screening_batch_id": str(batch.id),
                "source_row_number": row.row_number,
                "source_column": observation.column,
                "source_text": observation.source_text,
                "plate_key": row.plate_key,
                "well": row.well,
            },
            data_source_id=source.id,
            acquisition_source_segment=segment,
            operation="screening_import_result",
        )


def publish_culture(
    db: Session,
    batch: ScreeningImportBatch,
    inputs: PublicationInputs,
    ctx: AuditContext,
    resolver: UnitResolver,
    unit_fingerprints: dict[str, str],
    metrics: dict[UUID, MeasurementType],
) -> tuple[dict[int, dict], set[UUID], dict]:
    """Publish the culture rows and their observations into the experiment."""
    runs = {
        row.row_number: Run(
            id=uuid4(),
            workspace_id=batch.workspace_id,
            name=row.run_name or culture_placement(row.plate_key, row.well),
            status=RunStatus.COMPLETED,
            execution_kind=RunExecutionKind.CULTURE_WELL.value,
            timezone=inputs.mapping.timezone,
            origin_ts_utc=row.source_time.origin_ts_utc,
            origin_kind="declared" if row.source_time.origin_ts_utc is not None else None,
            run_metadata={
                "screening_batch_id": str(batch.id),
                "plate_key": row.plate_key,
                "well": row.well,
            },
        )
        for row in inputs.rows
    }
    db.add_all(runs.values())
    db.flush()
    context = CommandContext(
        receipt_id=batch.receipt_id,
        workspace_id=batch.workspace_id,
        actor=inputs.actor,
        audit=ctx,
        request=CommandRequest(
            operation="screening.imports.publish",
            idempotency_key=str(batch.id),
            path={"batch_id": str(batch.id)},
            body={
                "bindings": [
                    {
                        "run_id": str(runs[row.row_number].id),
                        "unit_id": str(inputs.items[row.row_number].unit_id),
                    }
                    for row in inputs.rows
                ]
            },
            precondition=versioned_etag(
                "experiment", batch.experiment_id, batch.expected_record_revision
            ),
        ),
    )
    binding = bind_executions(db, context, batch.experiment_id)
    published: dict[int, dict] = {}
    for row in inputs.rows:
        run = runs[row.row_number]
        source = create_screening_data_source(
            db,
            batch,
            run_id=run.id,
            mapping=inputs.mapping,
            relative_frame=row.source_time.frame == "relative",
        )
        segment = ensure_source_segment(
            db,
            source,
            channel_key=f"{row.plate_key}/{row.well}",
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
            placement=well_placement(row, "culture_well"),
        )
        time = row.source_time
        sample = create_sample(
            db,
            ctx=ctx,
            workspace_id=batch.workspace_id,
            run_id=run.id,
            sample_code=row.sample_code,
            sample_time_hours=time.elapsed_hours,
            sample_ts_utc=time.observed_ts_utc,
            sample_ts_raw=time.source_text.get("sample_ts_utc"),
            timezone=inputs.mapping.timezone if time.observed_ts_utc is not None else None,
            time_source="export",
            source_type="screening_import",
            data_source_id=source.id,
            metadata={"screening_batch_id": str(batch.id), "source_row_number": row.row_number},
            operation="screening_import_sample",
        )
        write_observations(
            db,
            batch=batch,
            ctx=ctx,
            row=row,
            sample=sample,
            source=source,
            segment=segment,
            mapping=inputs.mapping,
            resolver=resolver,
            unit_fingerprints=unit_fingerprints,
            metrics=metrics,
        )
        published[row.row_number] = {
            "run_id": run.id,
            "sample_id": sample.id,
            "acquisition_id": segment.acquisition_id,
            "data_source_id": source.id,
        }
    study = {
        "record_revision": str(binding.record_revision),
        "context_revision": str(binding.context_revision),
    }
    return published, {run.id for run in runs.values()}, study
