"""Preview a reviewed screening file and admit one all-or-nothing publication.

Preview writes operational rows only: a retained file, a batch and its normalized items.
No run, binding, sample or assay result exists until the worker publishes the batch in
one transaction.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.commands import versioned_etag
from app.core.screening_limits import PREVIEW_TTL_HOURS, REPORTED_PROBLEM_LIMIT
from app.core.source_interpretation import current_interpretation
from app.models.domain import (
    Acquisition,
    AssayResult,
    AuditAction,
    Experiment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    MeasurementType,
    Run,
    Sample,
    ScreeningImportBatch,
    ScreeningImportItem,
    ScreeningImportMode,
    ScreeningImportState,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.services.audit import stage_required_audit
from app.services.command_receipts import (
    CommandContext,
    CommandResult,
    ExperimentResultReference,
)
from app.services.experiments import assert_experiment_editable, visible_experiment
from app.services.initiating_authority import initiating_authority_fields
from app.services.screening_csv import (
    ScreeningManifest,
    ScreeningMapping,
    ScreeningProblem,
    ScreeningRow,
    parse_screening_csv,
)
from app.services.unit_resolution import load_unit_resolver, units_share_dimension
from app.services.upload_storage import resolve_upload_path

BATCH_ETAG_KIND = "screening_import"
PREVIEW_TTL = timedelta(hours=PREVIEW_TTL_HOURS)
MAX_CULTURE_POSITIONS = 500

CultureWellState = Literal[
    "unoccupied", "planned_unexecuted", "executed_no_result", "executed_with_result"
]


def culture_placement(plate_key: str, well: str) -> str:
    """Return the design unit placement one culture row names."""
    return f"{plate_key}/{well}"


@dataclass(frozen=True)
class PlateCell:
    """One named culture position and what the study currently holds there."""

    plate_key: str
    well: str
    state: CultureWellState
    unit_id: UUID | None = None
    run_id: UUID | None = None

    def as_dict(self) -> dict[str, object]:
        """Return the wire shape of the cell."""
        return {
            "plate_key": self.plate_key,
            "well": self.well,
            "state": self.state,
            "unit_id": None if self.unit_id is None else str(self.unit_id),
            "run_id": None if self.run_id is None else str(self.run_id),
        }


@dataclass(frozen=True)
class RowTarget:
    """The exact existing rows one source row will bind or append to."""

    unit_id: UUID | None = None
    sample_id: UUID | None = None
    run_id: UUID | None = None


@dataclass(frozen=True)
class ScreeningPreview:
    """What a preview reports: the batch it retained and everything blocking a commit."""

    batch: ScreeningImportBatch | None
    manifest: ScreeningManifest
    problems: tuple[ScreeningProblem, ...]
    problem_total: int
    plate: tuple[PlateCell, ...]
    record_revision: int
    context_revision: int


class ScreeningImportError(HTTPException):
    """A refusal that names the screening code the client can act on."""

    def __init__(self, status_code: int, code: str, **detail: object) -> None:
        super().__init__(status_code, detail={"code": code, **detail})


def visible_batch(
    db: Session, workspace_id: UUID, batch_id: UUID, *, lock: bool = False
) -> ScreeningImportBatch:
    """Load a visible batch, optionally holding its control row for update.

    Raises:
        HTTPException: The batch is unknown or owned by another workspace.
    """
    statement = select(ScreeningImportBatch).where(
        ScreeningImportBatch.workspace_id == workspace_id, ScreeningImportBatch.id == batch_id
    )
    if lock:
        statement = statement.with_for_update()
    batch = db.execute(statement.execution_options(populate_existing=True)).scalar_one_or_none()
    if batch is None:
        raise workspace_not_found("Screening import not found")
    return batch


def batch_etag(batch: ScreeningImportBatch) -> str:
    """Return the control ETag a commit and a poll both name."""
    return versioned_etag(BATCH_ETAG_KIND, batch.id, batch.control_revision)


def _mapping_problems(db: Session, mapping: ScreeningMapping) -> list[ScreeningProblem]:
    """Refuse a mapping that names an absent metric or unit, or an impossible conversion."""
    metric_ids = {column.measurement_type_id for column in mapping.columns}
    metrics = {
        row.id: row
        for row in db.execute(
            select(MeasurementType).where(MeasurementType.id.in_(metric_ids))
        ).scalars()
    }
    resolver = load_unit_resolver(db)
    problems: list[ScreeningProblem] = []
    for column in mapping.columns:
        metric = metrics.get(column.measurement_type_id)
        if metric is None:
            problems.append(
                ScreeningProblem(
                    "metric_unknown",
                    f"Column {column.column!r} maps to an unknown metric",
                    column=column.column,
                    value=str(column.measurement_type_id),
                )
            )
            continue
        if column.unit_id is None:
            continue
        unit = resolver.by_id(column.unit_id)
        if unit is None:
            problems.append(
                ScreeningProblem(
                    "unit_unknown",
                    f"Column {column.column!r} maps to an unknown unit",
                    column=column.column,
                    value=str(column.unit_id),
                )
            )
            continue
        canonical = resolver.canonical_unit(metric)
        if canonical is not None and not units_share_dimension(unit, canonical):
            problems.append(
                ScreeningProblem(
                    "unit_incompatible",
                    f"Column {column.column!r} maps {unit.symbol!r} to {metric.code!r}, whose "
                    f"canonical unit is {canonical.symbol!r}",
                    column=column.column,
                    value=unit.symbol,
                )
            )
    return problems


def _row_problem(code: str, message: str, row: ScreeningRow, column: str) -> ScreeningProblem:
    return ScreeningProblem(code, message, row=row.row_number, column=column)


def _culture_targets(
    db: Session,
    workspace_id: UUID,
    experiment: Experiment,
    manifest: ScreeningManifest,
) -> tuple[dict[int, RowTarget], list[ScreeningProblem], list[PlateCell]]:
    placements = {culture_placement(row.plate_key, row.well): row for row in manifest.rows}
    units = {
        row.placement: row
        for row in db.execute(
            select(ExperimentDesignUnit).where(
                ExperimentDesignUnit.workspace_id == workspace_id,
                ExperimentDesignUnit.experiment_id == experiment.id,
                ExperimentDesignUnit.retired_at.is_(None),
                ExperimentDesignUnit.placement.in_(list(placements)),
            )
        ).scalars()
    }
    executed_runs = _runs_with_results(
        db, {unit.current_run_id for unit in units.values() if unit.current_run_id is not None}
    )
    targets: dict[int, RowTarget] = {}
    problems: list[ScreeningProblem] = []
    plate: list[PlateCell] = []
    for placement, row in placements.items():
        unit = units.get(placement)
        if unit is None:
            plate.append(PlateCell(row.plate_key, row.well, "unoccupied"))
            problems.append(
                _row_problem(
                    "target_unit_missing",
                    f"Row {row.row_number}: no planned culture unit is placed at {placement}",
                    row,
                    "well",
                )
            )
            continue
        if unit.current_run_id is None:
            plate.append(
                PlateCell(row.plate_key, row.well, "planned_unexecuted", unit_id=unit.id)
            )
            targets[row.row_number] = RowTarget(unit_id=unit.id)
            continue
        state: CultureWellState = (
            "executed_with_result"
            if unit.current_run_id in executed_runs
            else "executed_no_result"
        )
        plate.append(
            PlateCell(
                row.plate_key, row.well, state, unit_id=unit.id, run_id=unit.current_run_id
            )
        )
        problems.append(
            _row_problem(
                "target_unit_bound",
                f"Row {row.row_number}: the unit at {placement} already has an execution",
                row,
                "well",
            )
        )
    problems.extend(_culture_capacity_problems(db, workspace_id, experiment, len(manifest.rows)))
    return targets, problems, plate


def _runs_with_results(db: Session, run_ids: set[UUID]) -> set[UUID]:
    if not run_ids:
        return set()
    return set(
        db.execute(
            select(AssayResult.run_id).where(AssayResult.run_id.in_(run_ids)).distinct()
        ).scalars()
    )


def _culture_capacity_problems(
    db: Session, workspace_id: UUID, experiment: Experiment, incoming: int
) -> list[ScreeningProblem]:
    positions = db.execute(
        select(func.count(ExperimentDesignUnit.id)).where(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment.id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.placement.isnot(None),
        )
    ).scalar_one()
    homes = db.execute(
        select(func.count(Run.id)).where(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment.id,
            Run.status != "archived",
        )
    ).scalar_one()
    problems = []
    if positions > MAX_CULTURE_POSITIONS:
        problems.append(
            ScreeningProblem(
                "study_positions_exceeded",
                f"The study declares {positions} placed positions; the limit is "
                f"{MAX_CULTURE_POSITIONS}",
            )
        )
    if homes + incoming > MAX_CULTURE_POSITIONS:
        problems.append(
            ScreeningProblem(
                "study_capacity_exceeded",
                f"The study holds {homes} executions and the file adds {incoming}; the limit "
                f"is {MAX_CULTURE_POSITIONS}",
            )
        )
    return problems


def _eligible_run_ids(db: Session, workspace_id: UUID, experiment_id: UUID) -> set[UUID]:
    homes = db.execute(
        select(Run.id).where(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment_id,
            Run.status != "archived",
        )
    ).scalars()
    references = db.execute(
        select(ExperimentReferenceRun.run_id).where(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.removed_at.is_(None),
        )
    ).scalars()
    return set(homes) | set(references)


def lock_assay_target_runs(
    db: Session, workspace_id: UUID, experiment_id: UUID, manifest: ScreeningManifest
) -> None:
    """Lock all candidate sample runs in UUID order before resolving replicate identities."""
    eligible = _eligible_run_ids(db, workspace_id, experiment_id)
    codes = {row.sample_reference for row in manifest.rows}
    db.execute(
        select(Run.id).where(
            Run.workspace_id == workspace_id,
            Run.id.in_(eligible),
            Run.id.in_(select(Sample.run_id).where(Sample.sample_code.in_(codes))),
        ).order_by(Run.id).with_for_update()
    ).all()


def _assay_targets(
    db: Session,
    workspace_id: UUID,
    experiment: Experiment,
    manifest: ScreeningManifest,
) -> tuple[dict[int, RowTarget], list[ScreeningProblem], list[PlateCell]]:
    eligible = _eligible_run_ids(db, workspace_id, experiment.id)
    codes = {row.sample_reference for row in manifest.rows if row.sample_reference}
    by_code: dict[str, list[Sample]] = {}
    if eligible and codes:
        for sample in db.execute(
            select(Sample).where(Sample.run_id.in_(eligible), Sample.sample_code.in_(codes))
        ).scalars():
            by_code.setdefault(sample.sample_code, []).append(sample)
    targets: dict[int, RowTarget] = {}
    problems: list[ScreeningProblem] = []
    for row in manifest.rows:
        matches = by_code.get(row.sample_reference or "", [])
        if not matches:
            problems.append(
                _row_problem(
                    "target_sample_missing",
                    f"Row {row.row_number}: sample {row.sample_reference!r} is not in this "
                    "study's home or reference runs",
                    row,
                    "sample_id",
                )
            )
            continue
        if len(matches) > 1:
            problems.append(
                _row_problem(
                    "target_sample_ambiguous",
                    f"Row {row.row_number}: sample {row.sample_reference!r} names "
                    f"{len(matches)} samples in this study; the file cannot say which",
                    row,
                    "sample_id",
                )
            )
            continue
        sample = matches[0]
        targets[row.row_number] = RowTarget(sample_id=sample.id, run_id=sample.run_id)
    problems.extend(_replay_problems(db, manifest, targets))
    return targets, problems, []


def _replay_problems(
    db: Session, manifest: ScreeningManifest, targets: dict[int, RowTarget]
) -> list[ScreeningProblem]:
    """Refuse a row whose plate coordinate or declared replicate identity is recorded.

    A replicate is identified twice over: by where it sat on the assay plate, and by the
    label the file declares for that sample. Either one already on record means this row
    is a replay, whichever well it now names.
    """
    run_ids = {target.run_id for target in targets.values() if target.run_id is not None}
    if not run_ids:
        return []
    placed = {
        (
            row.run_id,
            row.placement["plate_key"],
            row.placement["well"],
            row.technical_replicate_label,
        )
        for row in db.execute(
            select(Acquisition).where(
                Acquisition.run_id.in_(run_ids), Acquisition.placement.isnot(None)
            )
        ).scalars()
    }
    sample_ids = {target.sample_id for target in targets.values() if target.sample_id is not None}
    labelled = set(
        db.execute(
            select(AssayResult.sample_id, Acquisition.technical_replicate_label)
            .join(Acquisition, Acquisition.id == AssayResult.acquisition_id)
            .where(
                AssayResult.sample_id.in_(sample_ids),
                Acquisition.technical_replicate_label.isnot(None),
            )
            .distinct()
        ).all()
    )
    problems = []
    for row in manifest.rows:
        target = targets.get(row.row_number)
        if target is None:
            continue
        if (target.run_id, row.plate_key, row.well, row.technical_replicate_id) in placed:
            problems.append(
                _row_problem(
                    "replicate_identity_replayed",
                    f"Row {row.row_number}: plate {row.plate_key!r} well {row.well} replicate "
                    f"{row.technical_replicate_id!r} is already recorded for this sample's run",
                    row,
                    "technical_replicate_id",
                )
            )
        elif (target.sample_id, row.technical_replicate_id) in labelled:
            problems.append(
                _row_problem(
                    "replicate_identity_replayed",
                    f"Row {row.row_number}: replicate {row.technical_replicate_id!r} of sample "
                    f"{row.sample_reference!r} is already recorded, in another well",
                    row,
                    "technical_replicate_id",
                )
            )
    return problems


def resolve_targets(
    db: Session,
    workspace_id: UUID,
    experiment: Experiment,
    manifest: ScreeningManifest,
) -> tuple[dict[int, RowTarget], list[ScreeningProblem], list[PlateCell]]:
    """Bind every accepted row to the existing rows it will write into."""
    if not manifest.rows:
        return {}, [], []
    if manifest.mode is ScreeningImportMode.CULTURE_ENDPOINT:
        return _culture_targets(db, workspace_id, experiment, manifest)
    return _assay_targets(db, workspace_id, experiment, manifest)


def _item(
    batch: ScreeningImportBatch, row: ScreeningRow, target: RowTarget
) -> ScreeningImportItem:
    return ScreeningImportItem(
        id=uuid4(),
        workspace_id=batch.workspace_id,
        batch_id=batch.id,
        experiment_id=batch.experiment_id,
        mode=batch.mode,
        source_row_number=row.row_number,
        plate_key=row.plate_key,
        well=row.well,
        well_source_text=row.well_source_text,
        sample_code=row.sample_code,
        run_name=row.run_name,
        sample_reference=row.sample_reference,
        technical_replicate_id=row.technical_replicate_id,
        unit_id=target.unit_id,
        target_sample_id=target.sample_id,
        target_run_id=target.run_id,
        original_cells=dict(row.original_cells),
        observations=[observation.as_dict() for observation in row.observations],
        source_time=row.source_time.as_dict(),
    )


def _existing_batch(
    db: Session,
    *,
    workspace_id: UUID,
    experiment_id: UUID,
    mapping: ScreeningMapping,
    manifest: ScreeningManifest,
) -> ScreeningImportBatch | None:
    return db.execute(
        select(ScreeningImportBatch)
        .where(
            ScreeningImportBatch.workspace_id == workspace_id,
            ScreeningImportBatch.experiment_id == experiment_id,
            ScreeningImportBatch.mode == mapping.mode.value,
            ScreeningImportBatch.file_sha256 == manifest.file_sha256,
            ScreeningImportBatch.mapping_digest == mapping.digest,
            ScreeningImportBatch.parser_version == manifest.parser_version,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


class RetainedSourceError(Exception):
    """The retained file on disk is not the file the batch was previewed from."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def read_retained_source(db: Session, batch: ScreeningImportBatch) -> bytes:
    """Return the retained bytes, proving the file on disk is still the admitted one.

    The size and digest come from the file itself, not from the ``uploaded_files`` row
    the same writer filled in, so a replaced or truncated file is caught rather than
    confirmed.

    Raises:
        RetainedSourceError: The retained row or its file is gone or unreadable, or the
            file's length or SHA-256 is no longer the one the batch recorded.
    """
    uploaded = db.execute(
        select(UploadedFile).where(
            UploadedFile.id == batch.uploaded_file_id,
            UploadedFile.workspace_id == batch.workspace_id,
        )
    ).scalar_one_or_none()
    if uploaded is None or uploaded.file_path is None:
        raise RetainedSourceError("retained_source_missing", "Retained source is gone")
    stored = Path(uploaded.file_path)
    resolved = stored if stored.is_absolute() else resolve_upload_path(uploaded.file_path)
    try:
        measured = resolved.stat().st_size
        payload = resolved.read_bytes()
    except OSError as exc:
        raise RetainedSourceError(
            "retained_source_missing", f"Retained source is unreadable: {exc}"
        ) from exc
    if measured != batch.byte_length or len(payload) != batch.byte_length:
        raise RetainedSourceError(
            "retained_source_changed",
            f"Retained source is {measured} bytes; the batch recorded {batch.byte_length}",
        )
    if hashlib.sha256(payload).hexdigest() != batch.file_sha256:
        raise RetainedSourceError(
            "retained_source_changed", "Retained source no longer matches its admitted digest"
        )
    return payload


def create_preview(
    db: Session,
    *,
    actor: Principal,
    workspace_id: UUID,
    experiment_id: UUID,
    payload: bytes,
    mapping: ScreeningMapping,
    retain: Callable[[], UUID],
) -> ScreeningPreview:
    """Parse retained bytes against live targets and record the batch a commit can name.

    A file whose identity is already published returns that batch untouched. A batch
    already admitted for publication is refused rather than revalidated, because
    revalidating resets its state and discards the receipt a commit already answered.
    Any other unpublished batch of the same identity is revalidated in place, so a
    target that changed since the last preview is reported now rather than at
    publication.

    Raises:
        ScreeningImportError: The study is not open to an import, or this file is
            already admitted.
    """
    experiment = visible_experiment(db, workspace_id, experiment_id, lock=True)
    if experiment.status not in {"planned", "active"}:
        raise ScreeningImportError(409, "experiment_not_editable")
    interpretation = current_interpretation("assay", mapping.timezone)
    manifest = parse_screening_csv(payload, mapping, interpretation=interpretation)
    targets, target_problems, plate = resolve_targets(db, workspace_id, experiment, manifest)
    beyond_the_file = _mapping_problems(db, mapping) + target_problems
    problems = (list(manifest.problems) + beyond_the_file)[:REPORTED_PROBLEM_LIMIT]
    total = manifest.problem_total + len(beyond_the_file)

    batch = _existing_batch(
        db,
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        mapping=mapping,
        manifest=manifest,
    )
    if batch is not None and batch.state == ScreeningImportState.PUBLISHED:
        return ScreeningPreview(
            batch=batch,
            manifest=manifest,
            problems=(),
            problem_total=0,
            plate=tuple(plate),
            record_revision=experiment.record_revision,
            context_revision=experiment.context_revision,
        )
    if not manifest.rows:
        return ScreeningPreview(
            batch=None,
            manifest=manifest,
            problems=tuple(problems[:REPORTED_PROBLEM_LIMIT]),
            problem_total=total,
            plate=tuple(plate),
            record_revision=experiment.record_revision,
            context_revision=experiment.context_revision,
        )

    now = datetime.now(timezone.utc)
    if batch is None:
        batch = ScreeningImportBatch(
            id=uuid4(),
            workspace_id=workspace_id,
            experiment_id=experiment_id,
            mode=mapping.mode.value,
            parser_version=manifest.parser_version,
            plate_format=mapping.plate_format.value,
            uploaded_file_id=retain(),
            file_sha256=manifest.file_sha256,
            byte_length=manifest.byte_length,
            mapping=mapping.canonical,
            mapping_digest=mapping.digest,
            manifest_digest=manifest.digest,
            row_count=len(manifest.rows),
            mapped_metric_count=len(mapping.columns),
            problem_count=total,
            state=ScreeningImportState.PREVIEWED.value,
            expires_at=now + PREVIEW_TTL,
            **initiating_authority_fields(actor),
        )
        db.add(batch)
    else:
        if batch.state in {ScreeningImportState.QUEUED, ScreeningImportState.RUNNING}:
            raise ScreeningImportError(409, "screening_import_running")
        batch.state = ScreeningImportState.PREVIEWED.value
        batch.receipt_id = None
        batch.committed_at = None
        batch.expected_record_revision = None
        batch.expected_context_revision = None
        batch.failure_code = None
        batch.failure_detail = None
        batch.problem_count = total
        batch.row_count = len(manifest.rows)
        batch.manifest_digest = manifest.digest
        batch.expires_at = now + PREVIEW_TTL
        batch.control_revision += 1
        db.query(ScreeningImportItem).filter(
            ScreeningImportItem.batch_id == batch.id
        ).delete(synchronize_session=False)
    db.flush()
    db.add_all(
        _item(batch, row, targets.get(row.row_number, RowTarget()))
        for row in manifest.rows
        if row.row_number in targets
    )
    db.flush()
    return ScreeningPreview(
        batch=batch,
        manifest=manifest,
        problems=tuple(problems[:REPORTED_PROBLEM_LIMIT]),
        problem_total=total,
        plate=tuple(plate),
        record_revision=experiment.record_revision,
        context_revision=experiment.context_revision,
    )


def admit_commit(db: Session, context: CommandContext, batch_id: UUID) -> CommandResult:
    """Queue one publication for a previewed batch, or refuse the whole request.

    A batch that already published returns its original manifest reference, so a repeat
    commit of an accepted identity never appends a second set of rows.

    Raises:
        HTTPException: The batch is expired, still carries problems, names another
            manifest or mode, or its study moved since the preview.
    """
    body = context.request.body
    batch = visible_batch(db, context.workspace_id, batch_id, lock=True)
    if batch.state == ScreeningImportState.PUBLISHED:
        experiment = visible_experiment(db, context.workspace_id, batch.experiment_id)
        return CommandResult(
            200,
            BATCH_ETAG_KIND,
            batch.id,
            experiment.record_revision,
            experiment.context_revision,
            experiment.id,
            experiments=(
                ExperimentResultReference(
                    experiment.id, experiment.record_revision, experiment.context_revision
                ),
            ),
        )
    if batch.state in {ScreeningImportState.QUEUED, ScreeningImportState.RUNNING}:
        raise ScreeningImportError(409, "screening_import_running")
    if batch.manifest_digest != body["manifest_digest"]:
        raise ScreeningImportError(409, "manifest_digest_mismatch")
    if batch.mode != body["mode"]:
        raise ScreeningImportError(409, "mode_mismatch")
    if batch.problem_count:
        raise ScreeningImportError(
            409, "screening_import_has_problems", problem_total=batch.problem_count
        )
    if batch.expires_at <= datetime.now(timezone.utc):
        raise ScreeningImportError(409, "screening_preview_expired")
    experiment = visible_experiment(db, context.workspace_id, batch.experiment_id, lock=True)
    assert_experiment_editable(experiment, context.request.precondition)
    if experiment.context_revision != int(body["expected_context_revision"]):
        raise ScreeningImportError(
            409,
            "experiment_context_stale",
            expected_context_revision=str(experiment.context_revision),
        )
    _reverify_retained_source(db, batch)
    batch.state = ScreeningImportState.QUEUED.value
    for name, value in initiating_authority_fields(context.actor).items():
        setattr(batch, name, value)
    batch.receipt_id = context.receipt_id
    batch.committed_at = datetime.now(timezone.utc)
    batch.expected_record_revision = experiment.record_revision
    batch.expected_context_revision = experiment.context_revision
    batch.control_revision += 1
    db.flush()
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.SCREENING_IMPORT,
        target_id=str(batch.id),
        after={
            "experiment_id": str(batch.experiment_id),
            "receipt_id": str(context.receipt_id),
            "mode": batch.mode,
            "row_count": batch.row_count,
            "file_sha256": batch.file_sha256,
            "mapping_digest": batch.mapping_digest,
            "manifest_digest": batch.manifest_digest,
        },
        workspace_id=context.workspace_id,
    )
    return CommandResult(
        202,
        BATCH_ETAG_KIND,
        batch.id,
        experiment.record_revision,
        experiment.context_revision,
        experiment.id,
        experiments=(
            ExperimentResultReference(
                experiment.id, experiment.record_revision, experiment.context_revision
            ),
        ),
    )


def _reverify_retained_source(db: Session, batch: ScreeningImportBatch) -> None:
    try:
        read_retained_source(db, batch)
    except RetainedSourceError as exc:
        raise ScreeningImportError(409, exc.code) from exc
