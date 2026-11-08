"""Publish one admitted screening batch, whole or not at all.

Everything the batch writes commits in the caller's single transaction: the runs and
bindings a culture import creates, the acquisitions and results both modes append, the
per-item identities, the immutable result manifest and the fenced attempt release. A
refusal here leaves the study exactly as the preview found it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.clock import clock_time
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.core.authorization import (
    assert_deferred_credential_current,
    assert_live_workspace_authority,
)
from app.core.capabilities import require_capability_enabled
from app.core.source_interpretation import current_interpretation
from app.models.domain import (
    AuditAction,
    DataSource,
    MeasurementType,
    Run,
    Sample,
    ScreeningImportAttempt,
    ScreeningImportBatch,
    ScreeningImportItem,
    ScreeningImportMode,
    ScreeningImportState,
    ScreeningPlateFormat,
    TargetType,
    experiment_editable,
)
from app.schemas.auth import Principal
from app.services.acquisitions import ensure_source_segment
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.experiments import visible_experiment
from app.services.initiating_authority import (
    INITIATING_AUTHORITY_FIELDS,
    restore_initiating_authority,
)
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.screening_csv import ScreeningColumnMapping, ScreeningMapping, parse_screening_csv
from app.services.screening_culture import (
    PublicationInputs,
    create_screening_data_source,
    publish_culture,
    well_placement,
    write_observations,
)
from app.services.screening_imports import (
    RetainedSourceError,
    lock_assay_target_runs,
    read_retained_source,
    resolve_targets,
)
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    unit_evidence_fingerprints,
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
    fields = {name: getattr(batch, name) for name in INITIATING_AUTHORITY_FIELDS}
    try:
        actor = restore_initiating_authority(db, workspace_id=batch.workspace_id, fields=fields)
        assert_live_workspace_authority(db, actor, "technician")
        assert_deferred_credential_current(db, actor)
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
    if not experiment_editable(experiment.status):
        raise ScreeningPublicationError(
            "experiment_not_editable", f"The study is {experiment.status}"
        )
    if experiment.record_revision != batch.expected_record_revision:
        raise ScreeningPublicationError(
            "experiment_revision_changed", "The study changed after the import was admitted"
        )
    if batch.mode == ScreeningImportMode.SAMPLE_ASSAY:
        lock_assay_target_runs(db, batch.workspace_id, experiment.id, manifest)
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
    unit_fingerprints: dict[str, str],
    metrics: dict[UUID, MeasurementType],
) -> tuple[dict[int, dict], set[UUID], dict]:
    sources: dict[UUID, DataSource] = {}
    published: dict[int, dict] = {}
    for row in inputs.rows:
        item = inputs.items[row.row_number]
        source = sources.get(item.target_run_id)
        if source is None:
            source = create_screening_data_source(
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
            placement=well_placement(row, "assay_well"),
            acquired_ts_utc=row.source_time.observed_ts_utc,
        )
        sample = target_sample(db, batch, item)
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
            ScreeningImportAttempt.lease_expires_at > clock_time(),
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
    unit_fingerprints = unit_evidence_fingerprints(db)
    metrics = _metrics(db, inputs.mapping)
    publish = (
        publish_culture
        if batch.mode == ScreeningImportMode.CULTURE_ENDPOINT
        else _publish_sample_assay
    )
    published, run_ids, study = publish(
        db, batch, inputs, ctx, resolver, unit_fingerprints, metrics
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
    batch.result_digest = canonical_digest(manifest, ASCII_COMPACT)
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
