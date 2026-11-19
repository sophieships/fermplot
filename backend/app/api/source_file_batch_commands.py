"""Planning a batch of staged files under one approved revision, as one scoped command."""

import uuid

from fastapi import Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.command_routes import command_receipt, run_scoped_command
from app.api.source_file_split_commands import (
    Locked,
    lock_places,
    room_left,
    taken_names,
    unit_problem,
)
from app.core.authorization import active_workspace
from app.core.clock import statement_time
from app.core.commands import apply_receipt_headers
from app.kernel.refusals import BatchRefusal, NotVisible
from app.models.domain import (
    BatchFileOutcome,
    BatchFilePlace,
    SourceFileBatchFile,
    SourceProfileRevision,
    StagedSourceFile,
)
from app.schemas.auth import Principal
from app.schemas.source_file_batches import (
    BatchRow,
    SourceFileBatchReceiptRead,
    SourceFileBatchRequest,
    SourceFileBatchResultRead,
)
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    ExperimentResultReference,
)
from app.services.source_profiles import approved_revision
from app.services.staged_source_files import (
    LAYOUT_NOT_MATCHED,
    StagedDuplicate,
    matching_revision,
    staged_duplicates,
)

BATCH_OPERATION = "source_files.batch"
BATCH_RESULT_KIND = "source_file_batch"
BATCH_INVALID = "source_file_batch_invalid"


def _staged(
    db: Session, workspace_id: uuid.UUID, rows: list[BatchRow]
) -> dict[uuid.UUID, StagedSourceFile]:
    ids = {row.source_file_id for row in rows}
    found = {
        row.id: row
        for row in db.scalars(
            select(StagedSourceFile).where(
                StagedSourceFile.workspace_id == workspace_id,
                StagedSourceFile.id.in_(ids),
                StagedSourceFile.expires_at > statement_time(),
            )
        )
    }
    if set(found) != ids:
        raise NotVisible()
    return found


def _problems(
    db: Session,
    workspace_id: uuid.UUID,
    body: SourceFileBatchRequest,
    revision: SourceProfileRevision,
    staged: dict[uuid.UUID, StagedSourceFile],
    duplicates: dict[uuid.UUID, StagedDuplicate],
    locked: Locked,
) -> list[dict[str, str]]:
    names = {row.new_run_name.strip() for row in body.rows if row.new_run_name is not None}
    taken = taken_names(db, workspace_id, names)
    room = {key: room_left(db, workspace_id, key) for key in locked.experiments}
    matched = matching_revision(db, revision, staged)
    seen: set[tuple[str, object]] = set()

    def first(row: BatchRow) -> str | None:
        if ("file", row.source_file_id) in seen:
            return "source_file_repeated"
        seen.add(("file", row.source_file_id))
        if row.source_file_id not in matched:
            return LAYOUT_NOT_MATCHED
        if row.source_file_id in duplicates or row.run_id is not None:
            return None
        if row.destination is not None:
            if ("unit", row.destination.unit_id) in seen:
                return "unit_repeated"
            seen.add(("unit", row.destination.unit_id))
            return unit_problem(locked, room, row.destination)
        if row.new_run_name is None:
            return "destination_required"
        name = row.new_run_name.strip()
        if not name:
            return "run_name_invalid"
        if ("name", name) in seen:
            return "run_name_repeated"
        seen.add(("name", name))
        return "run_name_taken" if name in taken else None

    return [
        {"pointer": f"/rows/{position}", "code": code, "source_file_id": str(row.source_file_id)}
        for position, row in enumerate(body.rows)
        if (code := first(row)) is not None
    ]


def _file(
    context: CommandContext,
    revision_id: uuid.UUID,
    position: int,
    row: BatchRow,
    staged: StagedSourceFile,
    duplicate: StagedDuplicate | None,
    locked: Locked,
) -> SourceFileBatchFile:
    file = SourceFileBatchFile(
        workspace_id=context.workspace_id,
        receipt_id=context.receipt_id,
        position=position,
        source_file_id=row.source_file_id,
        filename=staged.original_name,
        source_profile_revision_id=revision_id,
        timezone=row.timezone,
    )
    if duplicate is not None:
        file.outcome, file.code = BatchFileOutcome.SKIPPED, f"duplicate_{duplicate}"
    elif row.destination is not None:
        file.place = BatchFilePlace.UNIT
        file.experiment_id, file.unit_id = row.destination.experiment_id, row.destination.unit_id
        experiment = locked.experiments[row.destination.experiment_id]
        file.expected_record_revision = experiment.record_revision
    elif row.run_id is not None:
        file.place, file.run_id = BatchFilePlace.RUN, row.run_id
    else:
        file.place = BatchFilePlace.NEW_RUN
        file.new_run_name = None if row.new_run_name is None else row.new_run_name.strip()
    return file


def plan_batch(
    *,
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    idempotency_key: str,
    body: SourceFileBatchRequest,
) -> SourceFileBatchReceiptRead:
    """Record where each staged file of a batch goes, or refuse every failing row.

    Every row is checked before anything is written. A file whose bytes are already in
    the workspace is recorded as skipped; nothing is ingested until the batch is.
    """
    workspace_id = active_workspace(actor).id
    command = CommandRequest(
        operation=BATCH_OPERATION,
        idempotency_key=idempotency_key,
        path={},
        body=body.model_dump(mode="json"),
    )

    def handler(context: CommandContext) -> CommandResult:
        revision = approved_revision(db, workspace_id, body.source_profile_revision_id, hold=True)
        staged = _staged(db, workspace_id, body.rows)
        duplicates = staged_duplicates(db, workspace_id, list(staged.values()))
        placed = [row for row in body.rows if row.source_file_id not in duplicates]
        locked = lock_places(db, workspace_id, placed, body.experiment_etags)
        problems = _problems(db, workspace_id, body, revision, staged, duplicates, locked)
        if problems:
            raise BatchRefusal(BATCH_INVALID, problems, error_total=len(problems))
        db.add_all(
            _file(
                context,
                revision.id,
                position,
                row,
                staged[row.source_file_id],
                duplicates.get(row.source_file_id),
                locked,
            )
            for position, row in enumerate(body.rows)
        )
        return CommandResult(
            201,
            BATCH_RESULT_KIND,
            context.receipt_id,
            None,
            None,
            experiments=tuple(
                ExperimentResultReference(
                    experiment.id, experiment.record_revision, experiment.context_revision
                )
                for experiment in locked.experiments.values()
            ),
        )

    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=handler,
        check_visibility=lambda: None,
        minimum_role="technician",
        capability=("planning" if any(row.destination is not None for row in body.rows) else None),
    )
    apply_receipt_headers(
        response,
        outcome.receipt,
        replayed=outcome.replayed,
        location=f"/api/source-file-batches/{outcome.receipt.id}",
    )
    return command_receipt(
        outcome.receipt,
        SourceFileBatchReceiptRead,
        result=SourceFileBatchResultRead(kind=BATCH_RESULT_KIND, id=outcome.receipt.id),
    )
