"""Watch numerical generations and admit stale published responses through system commands."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from functools import partial
from itertools import groupby
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Connection, func, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.core.clock import database_now
from app.core.digests import signed_lock_key
from app.core.job_status import JOB_LIVE
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.system_identity import SYSTEM_PRINCIPAL_ID, SYSTEM_REFRESH_OPERATION
from app.models.domain import (
    Experiment,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    Job,
    PilotCatalogueRegistration,
    ResponseJob,
    Run,
    ServicePrincipal,
    SystemRecomputeState,
    Workspace,
)
from app.models.experiments import SYSTEM_REFRESH_STATUSES
from app.schemas.catalogue_status import RecomputeGeneration, RecomputeStatus
from app.schemas.experiment_responses import RESPONSE_SPEC, SystemRefreshRequest
from app.services import retained_execution, scientific_methods
from app.services.balance.evaluator.methods import BALANCE_METHODS
from app.services.balance.retained import resolve as retained_balance
from app.services.balance.retained.plan_admission import ResponsePlanAdmission
from app.services.command_receipts import CommandOutcome, CommandRequest, run_system_command
from app.services.command_transactions import CommandBusyError, execute_bounded_command
from app.services.pilot_catalogue_plans import (
    active_plan_registration,
    changed_plan_rows,
    current_schema,
    registered_plan,
)
from app.services.response_dependencies import (
    CurrentCellInputs,
    CurrentResponseDigests,
    consumed_dependencies,
    current_response_dependencies,
    matching_response_jobs,
    published_response_dependencies,
    system_result_is_stale,
)
from app.services.response_implementations import response_implementation_digests
from app.services.response_input_digests import ResponseInputDigests
from app.services.response_jobs import (
    check_recompute_visibility,
    prepare_system_refresh,
    system_job_eligible,
)
from app.services.response_spec_versions import latest_spec_versions
from app.services.scientific_admission import system_queue_available
from app.services.scientific_catalog import CatalogueEpochChanged, read_catalog_epoch

WAKE_KIND = "system_recompute"
_LOCK_KEY = signed_lock_key(b"system-recompute")
type Scope = tuple[UUID, UUID]
type RunsBySpec = dict[UUID, list[UUID]]


def recompute_status(db: Session, workspace_id: UUID) -> RecomputeStatus:
    """Read the last checkpoint with counts for the caller's workspace."""
    state = db.get_one(SystemRecomputeState, 1)
    counts = state.progress.get(str(workspace_id), {})
    return RecomputeStatus(
        status=state.status,
        generation=state.sweeping_generation or state.swept_generation,
        blocked_reason=state.blocked_reason,
        pending_experiments=counts.get("pending_experiments", 0),
        pending_cells=counts.get("pending_cells", 0),
        failed_cells=counts.get("failed_cells", 0),
    )


def _generation(db: Session, plan: PilotCatalogueRegistration | None) -> RecomputeGeneration:
    return RecomputeGeneration(
        evaluator_version=scientific_methods.EVALUATOR_VERSION,
        resolver_version=retained_execution.RESOLVER_VERSION,
        balance_method_versions={key: item.version for key, item in BALANCE_METHODS.items()},
        balance_resolver_version=retained_balance.BALANCE_RESOLVER_VERSION,
        catalogue_epoch=str(read_catalog_epoch(db)),
        plan_registration_id=None if plan is None else plan.id,
        plan_digest=None if plan is None else plan.plan_digest,
    )


def _older_code(generation: RecomputeGeneration, previous: dict[str, Any] | None) -> bool:
    return previous is not None and (
        generation.evaluator_version < previous["evaluator_version"]
        or generation.resolver_version < previous["resolver_version"]
        or (generation.balance_resolver_version or 0)
        < (previous.get("balance_resolver_version") or 0)
        or any(
            (generation.balance_method_versions or {}).get(method, 0) < version
            for method, version in (previous.get("balance_method_versions") or {}).items()
        )
    )


def _plan_refusal(db: Session, plan: PilotCatalogueRegistration | None, epoch: int) -> str | None:
    if plan is None:
        return "pilot_plan_inactive"
    if not current_schema(plan.plan):
        return "pilot_plan_stale"
    try:
        registered_plan(plan)
    except ValidationError:
        return "pilot_plan_invalid"
    return "pilot_plan_stale" if changed_plan_rows(db, plan, epoch) is not None else None


def _system_refusal(db: Session) -> str | None:
    identity_active = db.scalar(
        select(ServicePrincipal.is_active).where(
            ServicePrincipal.id == SYSTEM_PRINCIPAL_ID, ServicePrincipal.kind == "system"
        )
    )
    return None if identity_active is True else "system_identity_inactive"


def _stale_cells(
    db: Session, digests: CurrentResponseDigests, admitting_plan: PilotCatalogueRegistration | None
) -> Iterator[tuple[Scope, ExperimentResponseResult, ExperimentResponseSpecVersion, int]]:
    pointer = ExperimentResponseResult
    spec = aliased(ExperimentResponseSpecVersion, latest_spec_versions().subquery())
    reference = (
        select(ExperimentReferenceRun.id)
        .where(
            ExperimentReferenceRun.workspace_id == pointer.workspace_id,
            ExperimentReferenceRun.experiment_id == pointer.experiment_id,
            ExperimentReferenceRun.run_id == pointer.run_id,
            ExperimentReferenceRun.removed_at.is_(None),
        )
        .exists()
    )
    rows = db.execute(
        published_response_dependencies()
        .add_columns(spec, Run.data_revision)
        .join(Experiment, Experiment.id == pointer.experiment_id)
        .join(Workspace, Workspace.id == pointer.workspace_id)
        .join(Run, Run.id == pointer.run_id)
        .join(ExperimentResponseDefinition, ExperimentResponseDefinition.id == pointer.response_id)
        .join(spec, spec.response_id == pointer.response_id)
        .where(
            Workspace.status == "active",
            Experiment.status.in_(SYSTEM_REFRESH_STATUSES),
            Run.status != ARCHIVED_RUN_STATUS,
            ExperimentResponseDefinition.retired_at.is_(None),
            pointer.spec_version_id == spec.id,
            or_(Run.experiment_id == pointer.experiment_id, reference),
        )
        .order_by(
            pointer.workspace_id, pointer.experiment_id, pointer.spec_version_id, pointer.run_id
        )
        .execution_options(yield_per=512)
    )
    admission = (
        ResponsePlanAdmission(db, admitting_plan.plan) if admitting_plan is not None else None
    )
    specs = {}
    for result, resolver, catalogue, approval, version, data_revision in rows:
        consumed = consumed_dependencies(
            result, resolver, ResponseInputDigests(catalogue, approval)
        )
        if not system_result_is_stale(
            consumed,
            CurrentCellInputs(
                spec_version_id=version.id,
                spec_version=version.version,
                method=version.method,
                run_data_revision=data_revision,
                input_digests=digests.inputs(consumed),
            ),
        ):
            continue
        if admission is not None:
            if version.id not in specs:
                document = RESPONSE_SPEC.validate_python(version.spec)
                specs[version.id] = None if admission.spec_refusal(document) else document
            document = specs[version.id]
            if (
                document is None
                or admission.run_refusal(result.workspace_id, result.run_id, document) is not None
            ):
                continue
        yield (
            (result.workspace_id, result.experiment_id),
            result,
            version,
            data_revision,
        )


def _live_generation_jobs(db: Session, generation: RecomputeGeneration) -> bool:
    implementations = [
        response_implementation_digests(method) for method in (None, *BALANCE_METHODS)
    ]
    return db.execute(
        select(
            select(Job.id)
            .join(ResponseJob, ResponseJob.id == Job.id)
            .where(
                Job.credential_kind == "system",
                JOB_LIVE.sql(Job.state),
                tuple_(
                    ResponseJob.implementation_digest, ResponseJob.resolver_implementation_digest
                ).in_(implementations),
                ResponseJob.catalogue_epoch == int(generation.catalogue_epoch),
                ResponseJob.plan_registration_id == generation.plan_registration_id,
                ResponseJob.plan_digest == generation.plan_digest,
            )
            .exists()
        )
    ).scalar_one()


def _progress(
    db: Session, digests: CurrentResponseDigests, plan: PilotCatalogueRegistration | None
) -> tuple[dict[str, Counter[str]], dict[Scope, RunsBySpec]]:
    progress: dict[str, Counter[str]] = defaultdict(Counter)
    requests: dict[Scope, RunsBySpec] = {}
    for scope, rows in groupby(_stale_cells(db, digests, plan), key=lambda row: row[0]):
        workspace_id, experiment_id = scope
        cells = list(rows)
        counts = progress[str(workspace_id)]
        if plan is None:
            counts.update(pending_experiments=1, pending_cells=len(cells))
            continue
        job_digests = [
            current_response_dependencies(
                workspace_id=workspace_id,
                experiment_id=experiment_id,
                run_id=result.run_id,
                response_id=result.response_id,
                spec_version_id=result.spec_version_id,
                spec_digest=version.spec_digest,
                method=version.method,
                run_data_revision=data_revision,
                catalogue_epoch=digests.epoch,
                plan_registration_id=plan.id,
                plan_digest=plan.plan_digest,
            ).digest
            for _, result, version, data_revision in cells
        ]
        matching = matching_response_jobs(
            db, workspace_id, experiment_id, job_digests, for_system=True
        )
        runs: RunsBySpec = defaultdict(list)
        pending = 0
        for (_, result, _, _), digest in zip(cells, job_digests, strict=True):
            job = matching.get(digest)
            if system_job_eligible(job):
                runs[result.spec_version_id].append(result.run_id)
                pending += 1
            elif job is not None and JOB_LIVE.holds(job.state):
                pending += 1
        counts.update(
            pending_experiments=int(pending > 0),
            pending_cells=pending,
            failed_cells=len(cells) - pending,
        )
        if runs:
            requests[scope] = runs
    return progress, requests


def _checkpoint(db: Session) -> dict[Scope, RunsBySpec]:
    state = db.get_one(SystemRecomputeState, 1)
    plan = active_plan_registration(db)
    generation = _generation(db, plan)
    if any(
        _older_code(generation, previous)
        for previous in (state.swept_generation, state.sweeping_generation)
    ):
        return {}
    payload = generation.model_dump(mode="json")
    if state.status == "settled" and state.swept_generation == payload:
        return {}

    epoch = int(generation.catalogue_epoch)
    plan_refusal = _plan_refusal(db, plan, epoch)
    selected = (
        plan
        if plan is not None and plan_refusal != "pilot_plan_invalid" and current_schema(plan.plan)
        else None
    )
    digests = CurrentResponseDigests(
        db,
        epoch,
        selected.id if selected is not None else None,
        selected.plan if selected is not None else None,
    )
    progress, requests = _progress(db, digests, plan if plan_refusal is None else None)
    reason = (plan_refusal if progress else None) or _system_refusal(db)
    pending = reason is None and (
        any(counts["pending_cells"] for counts in progress.values())
        or _live_generation_jobs(db, generation)
    )
    now = database_now(db)
    if payload != state.sweeping_generation:
        state.started_at = now
    state.checked_at = now
    state.progress = {workspace: dict(counts) for workspace, counts in progress.items()}
    state.blocked_reason = reason
    state.sweeping_generation = payload
    if reason is not None:
        state.status = "blocked"
        return {}
    if pending:
        state.status = "sweeping"
    else:
        state.status = "settled"
        state.settled_at = now
        state.swept_generation = payload
        state.sweeping_generation = None
    return requests


def execute_system_command(
    db: Session, *, workspace_id: UUID, experiment_id: UUID, refresh: SystemRefreshRequest
) -> CommandOutcome:
    """Refresh selected stale responses in the workspace that owns the experiment."""
    body = refresh.model_dump(mode="json")
    body["run_ids"].sort()
    body["spec_version_ids"].sort()
    request = CommandRequest(
        operation=SYSTEM_REFRESH_OPERATION,
        idempotency_key=None,
        path={"experiment_id": str(experiment_id)},
        body=body,
    )
    return run_system_command(
        db,
        workspace_id=workspace_id,
        request=request,
        prepare=partial(prepare_system_refresh, db, workspace_id, experiment_id, request),
        check_visibility=partial(check_recompute_visibility, db, workspace_id, experiment_id, body),
    )


def _admit(db: Session, requests: dict[Scope, RunsBySpec], stopping: Callable[[], bool]) -> None:
    for (workspace_id, experiment_id), selections in requests.items():
        for spec_id, run_ids in selections.items():
            if stopping():
                return
            available = system_queue_available(db, workspace_id)
            if available == 0:
                break
            refresh = SystemRefreshRequest(
                run_ids=run_ids[:available], spec_version_ids=[spec_id], cause="System recompute"
            )
            try:
                execute_system_command(
                    db, workspace_id=workspace_id, experiment_id=experiment_id, refresh=refresh
                )
            except (CommandBusyError, CatalogueEpochChanged):
                continue
            except HTTPException as exc:
                if exc.status_code not in (401, 404, 409):
                    raise


def check_recompute(connection: Connection, *, stopping: Callable[[], bool]) -> None:
    """Take one sweep checkpoint and dispatch its work, one worker at a time."""
    locked = connection.scalar(select(func.pg_try_advisory_lock(_LOCK_KEY)))
    # A session lock survives rollback, so the command runner can own its own transaction.
    connection.rollback()
    if not locked:
        return
    try:
        with Session(connection) as db:
            requests = execute_bounded_command(db, lambda _: _checkpoint(db))
            _admit(db, requests, stopping)
    finally:
        connection.execute(select(func.pg_advisory_unlock(_LOCK_KEY)))
        connection.rollback()
