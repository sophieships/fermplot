"""Ingesting a planned batch a step at a time, each staged file under its own upload command."""

import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.command_routes import run_scoped_command
from app.api.endpoints import upload as upload_endpoint
from app.api.source_file_split_commands import taken_names
from app.api.upload_destination_commands import queue_destination_ingestion
from app.api.upload_files import (
    StagedUpload,
    StreamedUpload,
    cleanup_upload_file,
    new_uploaded_file,
    open_staged_source,
    promote_upload,
    publish_uploaded_file,
)
from app.api.upload_sources import (
    attach_to_existing_run,
    create_run_and_datasource,
    find_duplicate_datasource,
    queue_ingestion,
    stage_upload_audits,
)
from app.auth import active_workspace
from app.core.layout_profile import LayoutProfile
from app.core.profiled_samples import samples_interpretation
from app.core.profiled_table import profiled_interpretation
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import versioned_etag
from app.models.domain import (
    BatchFileOutcome,
    BatchFilePlace,
    DataSource,
    Experiment,
    Run,
    SourceFileBatchFile,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.upload_destination import UploadDestination
from app.services import upload_storage
from app.services.command_receipts import CommandContext, CommandRequest, CommandResult
from app.services.experiments import visible_experiment
from app.services.source_file_preview import parse_staged_file
from app.services.source_profile_tables import revision_layout
from app.services.source_profiles import approved_revision, check_upload_revision
from app.services.staged_source_files import (
    LAYOUT_NOT_MATCHED,
    claim_staged_file,
    matching_revision,
    new_run_name,
    staged_bytes,
    staged_duplicates,
    visible_staged_file,
)
from app.services.upload_destination import bound_intents, lock_destination

BATCH_STEP = 25
FILE_RESULT_KIND = "source_file_batch_file"
STAGED_FILE_MISSING = "staged_file_missing"
DUPLICATE_INGESTED = "duplicate_ingested"
UNCLASSIFIED_REFUSAL = "upload_refused"


@dataclass
class _Placed:
    run: Run
    new_run: bool
    uploaded: UploadedFile
    source: DataSource
    experiment: Experiment | None


def _code(exc: Refusal | HTTPException) -> str:
    detail = exc.detail
    code = detail.get("code") if isinstance(detail, dict) else None
    return str(code)[:64] if code else UNCLASSIFIED_REFUSAL


def _place(
    db: Session, file: SourceFileBatchFile, staged: StagedUpload, workspace_id: uuid.UUID
) -> _Placed | None:
    """Check a file's place as its upload command commits, and stage its run and source.

    Returns None, placing nothing, when a data source in the workspace holds the bytes.
    """
    claimed = claim_staged_file(db, workspace_id, file.source_file_id)
    if claimed is not None and (
        staged_duplicates(db, workspace_id, [claimed]).get(claimed.id) == "ingested"
    ):
        return None
    revision = check_upload_revision(
        db, workspace_id, file.source_profile_revision_id, staged.checksum
    )
    if claimed is not None and not matching_revision(db, revision, [claimed.id]):
        raise Refusal(RefusalKind.INVALID, LAYOUT_NOT_MATCHED)
    experiment, run = None, None
    if file.place == BatchFilePlace.UNIT:
        if file.experiment_id is None or file.unit_id is None:
            raise NotVisible()
        visible_experiment(db, workspace_id, file.experiment_id, lock=True)
        bound = bound_intents(db, file.receipt_id, file.experiment_id)
        experiment = lock_destination(
            db,
            workspace_id=workspace_id,
            destination=UploadDestination(experiment_id=file.experiment_id, unit_id=file.unit_id),
            precondition=versioned_etag(
                "experiment", file.experiment_id, (file.expected_record_revision or 0) + bound
            ),
        )
    interpretation = staged.interpretation
    if file.place == BatchFilePlace.RUN:
        run = (
            None
            if file.run_id is None
            else db.scalar(
                select(Run)
                .where(Run.workspace_id == workspace_id, Run.id == file.run_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        if run is None:
            raise NotVisible()
        if (
            find_duplicate_datasource(db, str(run.id), staged.checksum, interpretation.fingerprint)
            is not None
        ):
            raise Refusal(RefusalKind.CONFLICT, "source_already_in_run")
        if run.timezone is None and interpretation.timezone is not None:
            run.timezone = interpretation.timezone
    elif file.new_run_name is not None and taken_names(db, workspace_id, {file.new_run_name}):
        raise Refusal(RefusalKind.CONFLICT, "run_name_taken")
    run_name = file.new_run_name or new_run_name(db, staged.safe_name, revision.id, claimed)
    if claimed is not None:
        db.delete(claimed)
    uploaded = new_uploaded_file(db, staged, workspace_id, file.timezone)
    if run is None:
        run, source = create_run_and_datasource(
            db,
            safe_name=staged.safe_name,
            interpretation=interpretation,
            uploaded_file=uploaded,
            checksum=staged.checksum,
            workspace_id=workspace_id,
            source_kind=staged.source_kind,
            source_profile_revision_id=file.source_profile_revision_id,
            run_name=run_name,
        )
        return _Placed(run, True, uploaded, source, experiment)
    source = attach_to_existing_run(
        db,
        run=run,
        safe_name=staged.safe_name,
        interpretation=interpretation,
        uploaded_file=uploaded,
        checksum=staged.checksum,
        workspace_id=workspace_id,
        source_kind=staged.source_kind,
        source_profile_revision_id=file.source_profile_revision_id,
    )
    return _Placed(run, False, uploaded, source, experiment)


def _run_file_command(
    request: Request,
    db: Session,
    actor: Principal,
    file: SourceFileBatchFile,
    staged: StagedUpload | None,
    refusal: str | None,
) -> Path | None:
    """Run one file's upload command, which queues its job or records why it was refused."""
    workspace_id, file_id = file.workspace_id, file.id
    receipt_id, unit_id, timezone = file.receipt_id, file.unit_id, file.timezone
    published: list[Path] = []
    enqueue = (
        upload_endpoint.enqueue_assay_ingestion_job
        if staged is not None and staged.source_kind == "assay"
        else upload_endpoint.enqueue_ingestion_job
    )

    def handler(context: CommandContext) -> CommandResult:
        row = db.scalar(
            select(SourceFileBatchFile)
            .where(SourceFileBatchFile.id == file_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None or row.outcome is not None:
            return CommandResult(200, FILE_RESULT_KIND, file_id, None, None)
        code = refusal or STAGED_FILE_MISSING
        if staged is not None and refusal is None:
            savepoint = db.begin_nested()
            try:
                placed = _place(db, row, staged, workspace_id)
                savepoint.commit()
            except (Refusal, HTTPException) as exc:
                savepoint.rollback()
                code = _code(exc)
            else:
                if placed is None:
                    row.outcome, row.code = BatchFileOutcome.SKIPPED, DUPLICATE_INGESTED
                    return CommandResult(200, FILE_RESULT_KIND, file_id, None, None)
                published.append(publish_uploaded_file(staged, placed.uploaded))
                if placed.experiment is not None and unit_id is not None:
                    job = queue_destination_ingestion(
                        enqueue,
                        db,
                        context,
                        timezone=timezone,
                        experiment=placed.experiment,
                        unit_id=unit_id,
                        receipt_id=receipt_id,
                        expected_record_revision=row.expected_record_revision,
                        stored_path=published[0],
                        source=placed.source,
                    )
                else:
                    job = queue_ingestion(
                        enqueue,
                        db,
                        context,
                        stored_path=published[0],
                        source=placed.source,
                        actor_name=context.audit.actor_name,
                        timezone=timezone,
                    )
                stage_upload_audits(
                    db,
                    ctx=context.audit,
                    workspace_id=workspace_id,
                    run=placed.run,
                    new_run=placed.new_run,
                    uploaded_file=placed.uploaded,
                    data_source=placed.source,
                    job=job,
                    checksum=staged.checksum,
                )
                row.outcome, row.data_source_id, row.job_id = (
                    BatchFileOutcome.QUEUED,
                    placed.source.id,
                    job.id,
                )
                return CommandResult(202, "ingestion_job", job.id, None, None)
        row.outcome, row.code = BatchFileOutcome.REFUSED, code
        return CommandResult(200, FILE_RESULT_KIND, file_id, None, None)

    try:
        run_scoped_command(
            request,
            db,
            actor,
            CommandRequest(
                operation="uploads.create",
                idempotency_key=f"{receipt_id}:{file.position}",
                path={"source_file_batch_id": str(receipt_id)},
                body={"position": file.position, "source_file_id": str(file.source_file_id)},
            ),
            handler=handler,
            check_visibility=lambda: None,
            minimum_role="technician",
            capability=None,
        )
    except BaseException:
        if staged is not None:
            cleanup_upload_file(
                published[0] if published else None,
                workspace_id,
                staged.file_id,
                staged.storage_root,
            )
        raise
    return published[0] if published else None


def _ingest_file(
    request: Request,
    db: Session,
    actor: Principal,
    file: SourceFileBatchFile,
    layout: LayoutProfile | str,
) -> None:
    root = upload_storage.resolve_upload_storage_dir()
    if isinstance(layout, str):
        _run_file_command(request, db, actor, file, None, layout)
        return
    with ExitStack() as stack:
        try:
            staged_source = staged_bytes(db, file.workspace_id, file.source_file_id)
            handle = stack.enter_context(open_staged_source(root, staged_source))
        except NotVisible:
            _run_file_command(request, db, actor, file, None, None)
            return
        samples = layout.target == "samples"
        interpretation = (samples_interpretation if samples else profiled_interpretation)(
            layout, file.timezone
        )

        def queue(streamed: StreamedUpload) -> tuple[None, Path | None]:
            if staged_source.reservation_id is not None:
                try:
                    row = visible_staged_file(db, file.workspace_id, file.source_file_id)
                    result = parse_staged_file(row, streamed.path, layout, file.timezone)
                except Refusal as exc:
                    return None, _run_file_command(request, db, actor, file, None, _code(exc))
                if not result["success"]:
                    return None, _run_file_command(
                        request, db, actor, file, None, result.get("error_code")
                    )
            staged = StagedUpload(
                file_id=str(staged_source.id),
                safe_name=Path(staged_source.name).name,
                path=streamed.path,
                checksum=streamed.checksum,
                interpretation=interpretation,
                file_kind="assay" if samples else "timeseries",
                source_kind="assay" if samples else "timeseries",
                storage_root=root,
                created_paths=streamed.created_paths,
                staged_file_id=staged_source.id,
                source_profile_revision_id=file.source_profile_revision_id,
            )
            return None, _run_file_command(request, db, actor, file, staged, None)

        promote_upload(
            db,
            file=handle,
            file_id=str(staged_source.id),
            workspace_id=file.workspace_id,
            staged_source=staged_source,
            storage_root=root,
            max_bytes=upload_storage.MAX_FILE_SIZE,
            queue=queue,
        )


def ingest_step(request: Request, db: Session, actor: Principal, batch_id: uuid.UUID) -> None:
    """Run the upload command of each of a batch's next pending files, in row order.

    A file whose bytes a data source in the workspace now holds is recorded as skipped, and
    a file whose command refuses it as refused, with the refusal's code; either way the
    next file runs. At most ``BATCH_STEP`` files run per step.

    Raises:
        NotVisible: When the workspace holds no batch with this id.
    """
    workspace_id = active_workspace(actor).id
    batch = select(SourceFileBatchFile).where(
        SourceFileBatchFile.workspace_id == workspace_id,
        SourceFileBatchFile.receipt_id == batch_id,
    )
    files = list(
        db.scalars(
            batch.where(SourceFileBatchFile.outcome.is_(None))
            .order_by(SourceFileBatchFile.position)
            .limit(BATCH_STEP)
        )
    )
    if not files:
        if db.scalar(batch.limit(1)) is None:
            raise NotVisible()
        return
    try:
        layout: LayoutProfile | str = revision_layout(
            approved_revision(db, workspace_id, files[0].source_profile_revision_id)
        )
    except Refusal as exc:
        layout = _code(exc)
    for file in files:
        _ingest_file(request, db, actor, file, layout)
