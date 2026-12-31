"""Splitting one staged file into runs, one series each, as one scoped command."""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from fastapi import Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.command_routes import command_receipt, run_scoped_command
from app.api.upload_destination_commands import queue_destination_ingestion
from app.api.upload_files import (
    StagedUpload,
    cleanup_upload_file,
    new_uploaded_file,
    publish_uploaded_file,
)
from app.api.upload_sources import (
    attach_to_existing_run,
    create_run_and_datasource,
    queue_ingestion,
    stage_upload_audits,
)
from app.auth import active_workspace, apply_receipt_headers, workspace_not_found
from app.core.layout_profile import parse_profile
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.core.source_interpretation import SourceInterpretation
from app.core.study_limits import PLANNING_LIMITS
from app.kernel.refusals import BatchRefusal, Refusal, RefusalKind
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    IngestionJob,
    Run,
    SourceFileSplitSeries,
)
from app.schemas.auth import Principal
from app.schemas.source_file_split import (
    RUN_NAME_CHARS,
    SourceFileSplitReceiptRead,
    SourceFileSplitResultRead,
    SplitRow,
)
from app.schemas.upload_destination import UploadDestination
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    ExperimentResultReference,
    advisory_lock_key,
)
from app.services.experiment_membership import ConfirmationBinding, confirmation_bindings
from app.services.experiments import (
    assert_experiment_revision,
    experiment_state_refusal,
    visible_experiment,
)
from app.services.run_discovery import failed_drop_draft
from app.services.source_profiles import check_upload_revision
from app.services.staged_source_files import claim_staged_file, imported_series, ingested_duplicate

SPLIT_OPERATION = "source_files.split"
SPLIT_RESULT_KIND = "source_file_split"
SPLIT_INVALID = "source_file_split_invalid"
SPLIT_DUPLICATE = "source_file_duplicate"


@dataclass(frozen=True)
class SplitPlan:
    """The rows of a split, and the one-series interpretation of each label the file holds."""

    rows: list[SplitRow]
    interpretations: dict[str, SourceInterpretation]
    etags: dict[uuid.UUID, str]
    timezone: str | None


class Placed(Protocol):
    """A row that may name an existing run or a planned unit to read a file into."""

    @property
    def run_id(self) -> uuid.UUID | None:
        """The existing run the row names."""

    @property
    def destination(self) -> UploadDestination | None:
        """The planned unit the row names."""


@dataclass(frozen=True)
class Locked:
    """The studies, planned units and runs a command's rows name, each locked for update."""

    experiments: dict[uuid.UUID, Experiment]
    units: dict[uuid.UUID, ExperimentDesignUnit]
    runs: dict[uuid.UUID, Run]
    confirmations: dict[uuid.UUID, ConfirmationBinding]


def lock_places(
    db: Session, workspace_id: uuid.UUID, rows: Sequence[Placed], etags: dict[uuid.UUID, str]
) -> Locked:
    """Lock each study at its ETag, then each planned unit and run the rows name.

    Raises:
        NotVisible: A study, unit or run is not in the workspace, or a unit not in its study.
        PreconditionRequiredError: A study has no ETag.
        PreconditionFailedError: A study's ETag is stale.
    """
    destinations = [row.destination for row in rows if row.destination is not None]
    experiments = {}
    for experiment_id in sorted({destination.experiment_id for destination in destinations}):
        experiment = visible_experiment(db, workspace_id, experiment_id, lock=True)
        assert_experiment_revision(experiment, etags.get(experiment_id))
        experiments[experiment_id] = experiment
    unit_ids = {destination.unit_id for destination in destinations}
    run_ids = {row.run_id for row in rows if row.run_id is not None}
    units = {
        unit.id: unit
        for unit in db.scalars(
            select(ExperimentDesignUnit)
            .where(
                ExperimentDesignUnit.workspace_id == workspace_id,
                ExperimentDesignUnit.id.in_(unit_ids),
            )
            .order_by(ExperimentDesignUnit.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    runs = {
        run.id: run
        for run in db.scalars(
            select(Run)
            .where(Run.workspace_id == workspace_id, Run.id.in_(run_ids))
            .order_by(Run.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    if set(units) != unit_ids or set(runs) != run_ids:
        raise workspace_not_found()
    if any(units[place.unit_id].experiment_id != place.experiment_id for place in destinations):
        raise workspace_not_found()
    validations = [u.id for u in units.values() if u.design_role == "validation"]
    return Locked(experiments, units, runs, confirmation_bindings(db, workspace_id, validations))


def room_left(db: Session, workspace_id: uuid.UUID, experiment_id: uuid.UUID) -> int:
    """Return how many more runs the study can home."""
    homes = db.scalar(
        select(func.count(Run.id)).where(
            Run.workspace_id == workspace_id,
            Run.experiment_id == experiment_id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
    )
    return PLANNING_LIMITS["home_runs"] - (homes or 0)


def unit_problem(
    locked: Locked, room: dict[uuid.UUID, int], destination: UploadDestination
) -> str | None:
    """Return why a file cannot be read into a planned unit, counting it against its room."""
    unit = locked.units[destination.unit_id]
    state = experiment_state_refusal(locked.experiments[destination.experiment_id])
    if state is not None:
        return state
    if unit.retired_at is not None:
        return "unit_retired"
    if unit.current_run_id is not None:
        return "unit_bound"
    check = locked.confirmations.get(unit.id)
    if check is not None and check.refusal is not None:
        return check.refusal
    room[destination.experiment_id] -= 1
    if room[destination.experiment_id] < 0:
        return "experiment_capacity_exceeded"
    return None


def taken_names(db: Session, workspace_id: uuid.UUID, names: set[str]) -> set[str]:
    """Return which of ``names`` a run of the workspace already has."""
    return set(
        db.scalars(
            select(Run.name).where(
                Run.workspace_id == workspace_id, Run.name.in_(names), ~failed_drop_draft()
            )
        )
    )


def _problems(
    db: Session, workspace_id: uuid.UUID, plan: SplitPlan, locked: Locked
) -> list[dict[str, str]]:
    names = {row.new_run_name.strip() for row in plan.rows if row.new_run_name is not None}
    taken = taken_names(db, workspace_id, names)
    room = {key: room_left(db, workspace_id, key) for key in locked.experiments}
    seen: set[tuple[str, object]] = set()

    def first(row: SplitRow) -> str | None:
        if row.series not in plan.interpretations:
            return "series_not_in_file"
        if ("series", row.series) in seen:
            return "series_repeated"
        seen.add(("series", row.series))
        if row.run_id is not None:
            if ("run", row.run_id) in seen:
                return "run_repeated"
            seen.add(("run", row.run_id))
            return None
        if row.destination is not None:
            if ("unit", row.destination.unit_id) in seen:
                return "unit_repeated"
            seen.add(("unit", row.destination.unit_id))
            return unit_problem(locked, room, row.destination)
        name = (row.new_run_name or "").strip()
        if not name:
            return "run_name_invalid"
        if ("name", name) in seen:
            return "run_name_repeated"
        seen.add(("name", name))
        return "run_name_taken" if name in taken else None

    return [
        {"pointer": f"/rows/{position}", "code": code, "series": row.series}
        for position, row in enumerate(plan.rows)
        if (code := first(row)) is not None
    ]


def queue_split(
    *,
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    idempotency_key: str,
    plan: SplitPlan,
    staged: StagedUpload,
    enqueue: Callable[..., IngestionJob],
) -> tuple[SourceFileSplitReceiptRead, Path | None]:
    """Create one source and job per row of a split in one command, or refuse every row.

    Every row is checked before anything is written; a refusal names each failing row's
    pointer, code and label, and nothing is created. A split read under a revision checks
    it again under a share lock on its profile, and records it on every source.
    """
    workspace_id = active_workspace(actor).id
    stored: list[Path] = []
    committed = False
    command = CommandRequest(
        operation=SPLIT_OPERATION,
        idempotency_key=idempotency_key,
        path={"source_file_id": str(staged.file_id)},
        body={
            "checksum": staged.checksum,
            "filename": staged.safe_name,
            "interpretation": staged.interpretation.as_dict(),
            "rows": [row.model_dump(mode="json") for row in plan.rows],
            "experiment_etags": {str(key): tag for key, tag in sorted(plan.etags.items())},
            **staged.references(),
        },
    )

    def check_visibility() -> None:
        runs = {row.run_id for row in plan.rows if row.run_id is not None}
        if runs:
            visible_runs = db.scalars(
                select(Run.id).where(Run.workspace_id == workspace_id, Run.id.in_(runs))
            )
            if set(visible_runs) != runs:
                raise workspace_not_found()
        destinations = {
            (row.destination.unit_id, row.destination.experiment_id)
            for row in plan.rows
            if row.destination is not None
        }
        if destinations:
            unit = ExperimentDesignUnit
            visible = db.execute(
                select(unit.id, unit.experiment_id)
                .join(Experiment, Experiment.id == unit.experiment_id)
                .where(
                    unit.workspace_id == workspace_id,
                    Experiment.workspace_id == workspace_id,
                    unit.id.in_({identity for identity, _ in destinations}),
                )
            )
            if {(unit_id, study_id) for unit_id, study_id in visible} != destinations:
                raise workspace_not_found()

    def handler(context: CommandContext) -> CommandResult:
        claimed = claim_staged_file(db, workspace_id, staged.staged_file_id)
        if claimed is not None:
            db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": advisory_lock_key(SPLIT_OPERATION, workspace_id, claimed.sha256)},
            )
            duplicate = ingested_duplicate(db, claimed)
            if duplicate is not None:
                previous = imported_series(db, claimed)
                base = parse_profile(staged.interpretation.options or "")
                if (
                    previous is None
                    or previous.layout != base.model_dump(mode="json")
                    or any(row.series in previous.labels for row in plan.rows)
                ):
                    raise Refusal(
                        RefusalKind.CONFLICT,
                        SPLIT_DUPLICATE,
                        ingested_source=duplicate.model_dump(mode="json"),
                    )
        if staged.source_profile_revision_id is not None:
            check_upload_revision(
                db,
                workspace_id,
                staged.source_profile_revision_id,
                staged.checksum,
                split_series={row.series for row in plan.rows},
            )
        locked = lock_places(db, workspace_id, plan.rows, plan.etags)
        problems = _problems(db, workspace_id, plan, locked)
        if problems:
            raise BatchRefusal(SPLIT_INVALID, problems, error_total=len(problems))
        if claimed is not None:
            db.delete(claimed)
        uploaded = new_uploaded_file(db, staged, workspace_id, plan.timezone)
        stored.append(publish_uploaded_file(staged, uploaded))
        stem = Path(staged.safe_name).stem
        for position, row in enumerate(plan.rows):
            interpretation = plan.interpretations[row.series]
            fields = {
                "safe_name": staged.safe_name,
                "uploaded_file": uploaded,
                "checksum": staged.checksum,
                "workspace_id": workspace_id,
                "source_kind": staged.source_kind,
                "source_id": uuid.uuid4(),
                "source_profile_revision_id": staged.source_profile_revision_id,
            }
            if row.run_id is not None:
                run = locked.runs[row.run_id]
                if run.timezone is None and interpretation.timezone is not None:
                    run.timezone = interpretation.timezone
                source = attach_to_existing_run(
                    db, run=run, interpretation=interpretation, **fields
                )
            else:
                name = row.new_run_name or f"{stem} {row.series}"
                run, source = create_run_and_datasource(
                    db,
                    drop_created=row.new_run_name is not None,
                    interpretation=interpretation,
                    run_name=name.strip()[:RUN_NAME_CHARS],
                    **fields,
                )
            if row.destination is not None:
                job = queue_destination_ingestion(
                    enqueue,
                    db,
                    context,
                    stored_path=stored[0],
                    source=source,
                    timezone=plan.timezone,
                    experiment=locked.experiments[row.destination.experiment_id],
                    unit_id=row.destination.unit_id,
                )
            else:
                job = queue_ingestion(
                    enqueue,
                    db,
                    context,
                    stored_path=stored[0],
                    source=source,
                    actor_name=context.audit.actor_name,
                    timezone=plan.timezone,
                )
            db.add(
                SourceFileSplitSeries(
                    workspace_id=workspace_id,
                    receipt_id=context.receipt_id,
                    position=position,
                    series=row.series,
                    run_id=run.id,
                    data_source_id=source.id,
                    job_id=job.id,
                )
            )
            stage_upload_audits(
                db,
                ctx=context.audit,
                workspace_id=workspace_id,
                run=run,
                new_run=row.run_id is None,
                uploaded_file=uploaded,
                data_source=source,
                job=job,
                checksum=staged.checksum,
            )
        return CommandResult(
            202,
            SPLIT_RESULT_KIND,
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

    try:
        outcome = run_scoped_command(
            request,
            db,
            actor,
            command,
            handler=handler,
            check_visibility=check_visibility,
            minimum_role="technician",
            capability=None,
        )
        committed = not outcome.replayed
    finally:
        if not committed:
            cleanup_upload_file(
                stored[0] if stored else None, workspace_id, staged.file_id, staged.storage_root
            )
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    receipt = command_receipt(
        outcome.receipt,
        SourceFileSplitReceiptRead,
        result=SourceFileSplitResultRead(kind=SPLIT_RESULT_KIND, id=outcome.receipt.id),
    )
    return receipt, stored[0] if committed and stored else None
