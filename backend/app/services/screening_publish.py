"""Publish one admitted screening batch, whole or not at all.

Everything the batch writes commits in the caller's single transaction: the runs and
bindings a culture import creates, the acquisitions and results both modes append, the
per-item identities, the immutable result manifest and the fenced attempt release. A
refusal here leaves the study exactly as the preview found it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.authorization import (
    assert_command_credential_current,
    assert_live_workspace_authority,
)
from app.core.capabilities import require_capability_enabled
from app.core.commands import versioned_etag
from app.core.source_interpretation import current_interpretation
from app.models.domain import (
    AcquisitionSourceSegment,
    AuditAction,
    DataSource,
    MeasurementType,
    Run,
    RunExecutionKind,
    Sample,
    ScreeningImportAttempt,
    ScreeningImportBatch,
    ScreeningImportItem,
    ScreeningImportMode,
    ScreeningImportState,
    ScreeningPlateFormat,
    TargetType,
)
from app.schemas.auth import Principal
from app.services.acquisitions import ensure_source_segment
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.experiment_membership import bind_executions
from app.services.experiments import visible_experiment
from app.services.initiating_authority import restore_initiating_authority
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.screening_csv import (
    ScreeningColumnMapping,
    ScreeningManifest,
    ScreeningMapping,
    ScreeningRow,
    canonical_digest,
    parse_screening_csv,
)
from app.services.screening_imports import (
    RetainedSourceError,
    culture_placement,
    read_retained_source,
    resolve_targets,
)
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    scientific_catalog_fingerprint,
)
from app.services.unit_resolution import UnitResolver, load_unit_resolver

RESULT_SCHEMA_VERSION = 1

# A code outside this set describes the host or the connection, not the request, so the
# batch may be claimed again; everything here needs a new reviewed user action.
PERMANENT_FAILURE_CODES = frozenset(
    {
        "authority_revoked",
        "batch_not_admitted",
        "catalogue_changed",
        "experiment_not_editable",
        "experiment_revision_changed",
        "item_count_mismatch",
        "manifest_changed",
        "mapping_changed",
        "retained_source_changed",
        "retained_source_missing",
        "source_already_published",
        "target_sample_missing",
        "targets_changed",
    }
)


class ScreeningPublicationError(Exception):
    """A refusal that names the closed failure code the batch records."""

    def __init__(self, code: str, message: str, detail: dict | None = None) -> None:
        self.code = code
        self.detail = detail
        super().__init__(message)

    @property
    def permanent(self) -> bool:
        """Return whether a further automatic attempt could ever succeed."""
        return self.code in PERMANENT_FAILURE_CODES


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


def stored_mapping(batch: ScreeningImportBatch) -> ScreeningMapping:
    """Rebuild the reviewed mapping the batch was admitted under."""
    stored = batch.mapping
    return ScreeningMapping(
        mode=ScreeningImportMode(stored["mode"]),
        plate_format=ScreeningPlateFormat(batch.plate_format),
        timezone=stored["timezone"],
        method=stored["method"],
        quality=stored["quality"],
        columns=tuple(
            ScreeningColumnMapping(
                column=column["column"],
                measurement_type_id=UUID(column["measurement_type_id"]),
                unit_id=None if column["unit_id"] is None else UUID(column["unit_id"]),
            )
            for column in stored["columns"]
        ),
    )


def retained_bytes(db: Session, batch: ScreeningImportBatch) -> bytes:
    """Read the retained source, refusing anything but the exact admitted bytes.

    Raises:
        ScreeningPublicationError: The file is gone, unreadable, or no longer the length
            and digest the batch was admitted under.
    """
    try:
        return read_retained_source(db, batch)
    except RetainedSourceError as exc:
        raise ScreeningPublicationError(exc.code, str(exc)) from exc


def _live_authority(db: Session, batch: ScreeningImportBatch) -> Principal:
    fields = {
        name: getattr(batch, name)
        for name in (
            "principal_id",
            "principal_type",
            "actor_name",
            "credential_kind",
            "session_id",
            "credential_expires_at",
            "api_key_fingerprint",
        )
    }
    try:
        actor = restore_initiating_authority(db, workspace_id=batch.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "technician")
        assert_command_credential_current(actor)
        require_capability_enabled("screening")
    except HTTPException as exc:
        raise ScreeningPublicationError(
            "authority_revoked", "The initiating authority no longer permits publication"
        ) from exc
    return actor


def _assert_source_unpublished(
    db: Session, batch: ScreeningImportBatch, run_ids: set[UUID]
) -> None:
    if not run_ids:
        return
    existing = db.execute(
        select(DataSource.id).where(
            DataSource.workspace_id == batch.workspace_id,
            DataSource.run_id.in_(run_ids),
            DataSource.checksum == batch.file_sha256,
        )
    ).first()
    if existing is not None:
        raise ScreeningPublicationError(
            "source_already_published", "These bytes are already a source of a target run"
        )


def revalidate(db: Session, batch: ScreeningImportBatch) -> PublicationInputs:
    """Recheck authority, bytes, manifest, membership and every target at the boundary.

    Raises:
        ScreeningPublicationError: Anything the admitted commit relied on has changed.
    """
    if batch.state not in {ScreeningImportState.QUEUED, ScreeningImportState.RUNNING}:
        raise ScreeningPublicationError("batch_not_admitted", "The batch is not admitted")
    actor = _live_authority(db, batch)
    mapping = stored_mapping(batch)
    if mapping.digest != batch.mapping_digest:
        raise ScreeningPublicationError("mapping_changed", "The stored mapping does not verify")
    manifest = parse_screening_csv(
        retained_bytes(db, batch),
        mapping,
        interpretation=current_interpretation("assay", mapping.timezone),
    )
    if manifest.digest != batch.manifest_digest or manifest.problem_total:
        raise ScreeningPublicationError(
            "manifest_changed", "The retained file no longer parses to the admitted manifest"
        )

    experiment = visible_experiment(db, batch.workspace_id, batch.experiment_id, lock=True)
    if experiment.status not in {"planned", "active"}:
        raise ScreeningPublicationError(
            "experiment_not_editable", f"The study is {experiment.status}"
        )
    if experiment.record_revision != batch.expected_record_revision:
        raise ScreeningPublicationError(
            "experiment_revision_changed", "The study changed after the import was admitted"
        )
    targets, problems, _ = resolve_targets(db, batch.workspace_id, experiment, manifest)
    if problems:
        raise ScreeningPublicationError(
            "targets_changed",
            "A target changed after the import was admitted",
            {"codes": sorted({problem.code for problem in problems})[:8]},
        )
    items = {
        item.source_row_number: item
        for item in db.execute(
            select(ScreeningImportItem)
            .where(ScreeningImportItem.batch_id == batch.id)
            .order_by(ScreeningImportItem.source_row_number)
        ).scalars()
    }
    if len(items) != batch.row_count or len(manifest.rows) != batch.row_count:
        raise ScreeningPublicationError(
            "item_count_mismatch", "The admitted rows and the retained file disagree"
        )
    for row in manifest.rows:
        item, target = items.get(row.row_number), targets.get(row.row_number)
        if item is None or target is None:
            raise ScreeningPublicationError(
                "item_count_mismatch", f"Row {row.row_number} has no admitted target"
            )
        if (item.unit_id, item.target_sample_id, item.target_run_id) != (
            target.unit_id,
            target.sample_id,
            target.run_id,
        ):
            raise ScreeningPublicationError(
                "targets_changed", f"Row {row.row_number} now resolves to another target"
            )
    _assert_source_unpublished(
        db, batch, {item.target_run_id for item in items.values() if item.target_run_id}
    )
    return PublicationInputs(manifest=manifest, mapping=mapping, items=items, actor=actor)


def _metrics(db: Session, mapping: ScreeningMapping) -> dict[UUID, MeasurementType]:
    ids = {column.measurement_type_id for column in mapping.columns}
    metrics = {
        row.id: row
        for row in db.execute(select(MeasurementType).where(MeasurementType.id.in_(ids))).scalars()
    }
    if len(metrics) != len(ids):
        raise ScreeningPublicationError("mapping_changed", "A mapped metric is no longer defined")
    return metrics


def _data_source(
    db: Session,
    batch: ScreeningImportBatch,
    *,
    run_id: UUID,
    mapping: ScreeningMapping,
    relative_frame: bool,
) -> DataSource:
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


def _well_placement(row: ScreeningRow, kind: str) -> dict:
    return {
        "schema_version": 1,
        "kind": kind,
        "plate_key": row.plate_key,
        "well": row.well,
    }


def _write_observations(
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
    catalogue_fingerprint: str,
    metrics: dict[UUID, MeasurementType],
) -> None:
    for observation in row.observations:
        create_assay_result(
            db,
            ctx=ctx,
            workspace_id=batch.workspace_id,
            sample=sample,
            metric=metrics[observation.measurement_type_id],
            unit=resolver.by_id(observation.unit_id),
            resolver=resolver,
            catalogue_fingerprint=catalogue_fingerprint,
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


def _publish_culture(
    db: Session,
    batch: ScreeningImportBatch,
    inputs: PublicationInputs,
    ctx: AuditContext,
    resolver: UnitResolver,
    catalogue_fingerprint: str,
    metrics: dict[UUID, MeasurementType],
) -> tuple[dict[int, dict], set[UUID], dict]:
    runs = {
        row.row_number: Run(
            id=uuid4(),
            workspace_id=batch.workspace_id,
            name=row.run_name or culture_placement(row.plate_key, row.well),
            status="completed",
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
        source = _data_source(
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
            placement=_well_placement(row, "culture_well"),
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
        _write_observations(
            db,
            batch=batch,
            ctx=ctx,
            row=row,
            sample=sample,
            source=source,
            segment=segment,
            mapping=inputs.mapping,
            resolver=resolver,
            catalogue_fingerprint=catalogue_fingerprint,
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


def target_sample(
    db: Session, batch: ScreeningImportBatch, item: ScreeningImportItem
) -> Sample:
    """Load the sample one admitted item appends to, inside the batch's own workspace.

    Raises:
        ScreeningPublicationError: No sample of that identity is on that run in this
            workspace, so nothing may be appended to it.
    """
    sample = db.execute(
        select(Sample)
        .join(Run, Run.id == Sample.run_id)
        .where(
            Sample.id == item.target_sample_id,
            Sample.run_id == item.target_run_id,
            Run.workspace_id == batch.workspace_id,
        )
    ).scalar_one_or_none()
    if sample is None:
        raise ScreeningPublicationError(
            "target_sample_missing",
            f"Row {item.source_row_number}: the target sample is not on run "
            f"{item.target_run_id} in this workspace",
        )
    return sample


def _publish_sample_assay(
    db: Session,
    batch: ScreeningImportBatch,
    inputs: PublicationInputs,
    ctx: AuditContext,
    resolver: UnitResolver,
    catalogue_fingerprint: str,
    metrics: dict[UUID, MeasurementType],
) -> tuple[dict[int, dict], set[UUID], dict]:
    sources: dict[UUID, DataSource] = {}
    published: dict[int, dict] = {}
    for row in inputs.rows:
        item = inputs.items[row.row_number]
        source = sources.get(item.target_run_id)
        if source is None:
            db.execute(
                select(Run.id)
                .where(Run.id == item.target_run_id, Run.workspace_id == batch.workspace_id)
                .with_for_update()
            ).one()
            source = _data_source(
                db, batch, run_id=item.target_run_id, mapping=inputs.mapping, relative_frame=False
            )
            sources[item.target_run_id] = source
        segment = ensure_source_segment(
            db,
            source,
            channel_key=f"{row.plate_key}/{row.well}/{row.technical_replicate_id}",
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
            technical_replicate_label=row.technical_replicate_id,
            placement=_well_placement(row, "assay_well"),
            acquired_ts_utc=row.source_time.observed_ts_utc,
        )
        sample = target_sample(db, batch, item)
        _write_observations(
            db,
            batch=batch,
            ctx=ctx,
            row=row,
            sample=sample,
            source=source,
            segment=segment,
            mapping=inputs.mapping,
            resolver=resolver,
            catalogue_fingerprint=catalogue_fingerprint,
            metrics=metrics,
        )
        published[row.row_number] = {
            "run_id": item.target_run_id,
            "sample_id": sample.id,
            "acquisition_id": segment.acquisition_id,
            "data_source_id": source.id,
        }
    return published, set(sources), {}


def _release_attempt(db: Session, attempt: ScreeningImportAttempt, now: datetime) -> None:
    """Release the claim only while this attempt still holds an unexpired lease.

    Raises:
        ScreeningPublicationError: The batch was reclaimed, so this attempt's writes must
            not commit.
    """
    released = db.execute(
        update(ScreeningImportAttempt)
        .where(
            ScreeningImportAttempt.id == attempt.id,
            ScreeningImportAttempt.token == attempt.token,
            ScreeningImportAttempt.released_at.is_(None),
            ScreeningImportAttempt.lease_expires_at > func.clock_timestamp(),
        )
        .values(released_at=now, outcome="published")
    )
    if released.rowcount != 1:
        raise ScreeningPublicationError("attempt_fenced", "The batch was claimed by another worker")


def publish_batch(
    db: Session, batch: ScreeningImportBatch, attempt: ScreeningImportAttempt
) -> dict:
    """Write every admitted row and the immutable result manifest in one transaction.

    Raises:
        ScreeningPublicationError: Nothing may commit; the caller rolls back and records
            only operational failure state.
    """
    inputs = revalidate(db, batch)
    ctx = AuditContext.from_worker(batch.actor_name, job_id=batch.id)
    resolver = load_unit_resolver(db)
    catalogue_epoch = read_catalog_epoch(db)
    catalogue_fingerprint = scientific_catalog_fingerprint(db)
    metrics = _metrics(db, inputs.mapping)
    publish = (
        _publish_culture
        if batch.mode == ScreeningImportMode.CULTURE_ENDPOINT
        else _publish_sample_assay
    )
    published, run_ids, study = publish(
        db, batch, inputs, ctx, resolver, catalogue_fingerprint, metrics
    )
    for row_number, identities in published.items():
        item = inputs.items[row_number]
        item.published_run_id = identities["run_id"]
        item.published_sample_id = identities["sample_id"]
        item.published_acquisition_id = identities["acquisition_id"]
        item.published_data_source_id = identities["data_source_id"]
    revisions = bump_run_data_revisions(db, workspace_id=batch.workspace_id, run_ids=run_ids)
    if read_catalog_epoch(db) != catalogue_epoch:
        raise ScreeningPublicationError(
            "catalogue_changed", "The scientific catalogue changed during publication"
        )
    fence_catalog_epoch(db, catalogue_epoch)
    now = datetime.now(timezone.utc)
    manifest = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "batch_id": str(batch.id),
        "experiment_id": str(batch.experiment_id),
        "mode": batch.mode,
        "file_sha256": batch.file_sha256,
        "mapping_digest": batch.mapping_digest,
        "manifest_digest": batch.manifest_digest,
        "parser_version": batch.parser_version,
        "counts": {
            "rows": len(inputs.rows),
            "runs_created": (
                len(run_ids) if batch.mode == ScreeningImportMode.CULTURE_ENDPOINT else 0
            ),
            "runs_affected": len(run_ids),
            "samples": len({identities["sample_id"] for identities in published.values()}),
            "acquisitions": len(published),
            "assay_results": sum(len(row.observations) for row in inputs.rows),
        },
        "run_revisions": [
            {"run_id": str(revision.run_id), "data_revision": str(revision.data_revision)}
            for revision in revisions
        ],
        "study": study,
        "items": [
            {
                "source_row_number": row_number,
                "plate_key": inputs.items[row_number].plate_key,
                "well": inputs.items[row_number].well,
                **{key: str(value) for key, value in identities.items()},
            }
            for row_number, identities in sorted(published.items())
        ],
    }
    with db.no_autoflush:
        state = db.execute(
            select(ScreeningImportBatch.state).where(ScreeningImportBatch.id == batch.id)
            .with_for_update()
        ).scalar_one()
    if state != ScreeningImportState.RUNNING:
        raise ScreeningPublicationError("attempt_fenced", "The batch is no longer running")
    batch.state = ScreeningImportState.PUBLISHED.value
    batch.result_manifest = manifest
    batch.result_digest = canonical_digest(manifest)
    batch.published_at = now
    batch.control_revision += 1
    stage_required_audit(
        db,
        ctx=ctx,
        action=AuditAction.INGEST,
        target_type=TargetType.SCREENING_IMPORT,
        target_id=str(batch.id),
        before={"state": ScreeningImportState.RUNNING.value},
        after={
            "state": batch.state,
            "result_digest": batch.result_digest,
            "counts": manifest["counts"],
            "attempt_token": str(attempt.token),
        },
        workspace_id=batch.workspace_id,
    )
    db.flush()
    _live_authority(db, batch)
    _release_attempt(db, attempt, now)
    return manifest
