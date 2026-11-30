"""All-or-nothing recompute admission and explicit cancellation of response jobs."""

from collections.abc import Sequence
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import workspace_not_found
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.core.job_status import JOB_TERMINAL
from app.core.response_job_status import RESPONSE_JOB_KIND
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.wire import versioned_etag
from app.models.domain import (
    AuditAction,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    Job,
    ResponseJob,
    ResponseJobBatch,
    Run,
    TargetType,
    experiment_editable,
)
from app.schemas.scientific_specs import MethodName, ScientificSpecV1
from app.services.audit import stage_required_audit
from app.services.command_receipts import (
    CommandContext,
    CommandResult,
    ExperimentResultReference,
    PreconditionFailedError,
    PreconditionRequiredError,
)
from app.services.experiment_responses import latest_spec_version
from app.services.experiments import assert_experiment_revision, visible_experiment
from app.services.jobs import NewJob, enqueue_many, request_cancel
from app.services.pilot_catalogue_plans import ActivePlan, active_plan, plan_admission_refusal
from app.services.prepared_study import _responses, _retained, prepared_cell
from app.services.response_dependencies import (
    current_response_dependencies,
    matching_response_jobs,
)
from app.services.scientific_admission import (
    AdmissionRefused,
    assert_queue_capacity,
    lock_workspace_control,
)
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch
from app.services.scientific_methods import IMPLEMENTATION_DIGEST

JOB_ETAG_KIND = "response_job"
_MAX_ATTEMPTS = FAMILY_POLICIES["response"].max_attempts


def _selection_conflict(pointer: str, code: str) -> None:
    raise HTTPException(
        409,
        detail={
            "code": "selection_ineligible",
            "errors": [{"pointer": pointer, "code": code}],
            "error_total": 1,
        },
    )


def _spec_versions(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    ids: list[str],
) -> dict[str, ExperimentResponseSpecVersion]:
    rows = (
        db.execute(
            select(ExperimentResponseSpecVersion)
            .where(
                ExperimentResponseSpecVersion.workspace_id == workspace_id,
                ExperimentResponseSpecVersion.experiment_id == experiment_id,
                ExperimentResponseSpecVersion.id.in_(ids),
            )
            .order_by(ExperimentResponseSpecVersion.id)
        )
        .scalars()
        .all()
    )
    if len(rows) != len(ids):
        raise workspace_not_found()
    return {str(row.id): row for row in rows}


def check_recompute_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, body: dict
) -> None:
    """Hide unknown or foreign runs and versions before permission checks and replay."""
    visible_experiment(db, workspace_id, experiment_id)
    run_ids = body["run_ids"]
    visible = (
        db.execute(select(Run.id).where(Run.workspace_id == workspace_id, Run.id.in_(run_ids)))
        .scalars()
        .all()
    )
    if len(visible) != len(run_ids):
        raise workspace_not_found()
    _spec_versions(db, workspace_id, experiment_id, body["spec_version_ids"])


def job_request_hash(
    *,
    run_id: UUID,
    spec_version_id: UUID,
    spec_digest: str,
    method: str,
    implementation_digest: str,
    plan_digest: str,
) -> str:
    """Return the immutable identity of one run/version computation request."""
    return canonical_digest(
        {
            "run_id": str(run_id),
            "spec_version_id": str(spec_version_id),
            "spec_digest": spec_digest,
            "method": method,
            "implementation_digest": implementation_digest,
            "plan_digest": plan_digest,
        },
        ASCII_COMPACT,
    )


def admit_recompute(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Queue one job per selected pair without a live matching job, or refuse the whole request."""
    return _admit_jobs(db, context, experiment_id, refresh=False)


def admit_refresh(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Admit only needed dependencies, preserving matching current, live and failed work."""
    return _admit_jobs(db, context, experiment_id, refresh=True)


def _admit_jobs(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    *,
    refresh: bool,
) -> CommandResult:
    body = context.request.body
    plan = active_plan(db)
    if plan is None:
        raise HTTPException(409, detail={"code": "pilot_plan_inactive"})
    epoch = read_catalog_epoch(db)
    if plan.registration.catalogue_epoch != epoch:
        raise HTTPException(409, detail={"code": "pilot_plan_stale"})
    lock_workspace_control(db, context.workspace_id)
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_experiment_revision(experiment, context.request.precondition)
    if not experiment_editable(experiment.status):
        raise HTTPException(409, detail={"code": "experiment_not_editable"})
    run_ids = [UUID(value) for value in body["run_ids"]]
    runs = {
        row.id: row
        for row in db.execute(
            select(Run)
            .where(Run.workspace_id == context.workspace_id, Run.id.in_(run_ids))
            .order_by(Run.id)
            .with_for_update(read=True, key_share=True)
        ).scalars()
    }
    if len(runs) != len(run_ids):
        raise workspace_not_found()
    references = set(
        db.execute(
            select(ExperimentReferenceRun.run_id).where(
                ExperimentReferenceRun.workspace_id == context.workspace_id,
                ExperimentReferenceRun.experiment_id == experiment_id,
                ExperimentReferenceRun.removed_at.is_(None),
                ExperimentReferenceRun.run_id.in_(run_ids),
            )
        ).scalars()
    )
    for index, run_id in enumerate(run_ids):
        run = runs[run_id]
        if run.status == ARCHIVED_RUN_STATUS:
            _selection_conflict(f"/run_ids/{index}", "run_archived")
        if run.experiment_id != experiment_id and run.id not in references:
            _selection_conflict(f"/run_ids/{index}", "run_not_in_study")
    versions = _spec_versions(db, context.workspace_id, experiment_id, body["spec_version_ids"])
    definitions = {
        row.id: row
        for row in db.execute(
            select(ExperimentResponseDefinition)
            .where(
                ExperimentResponseDefinition.id.in_(
                    {version.response_id for version in versions.values()}
                )
            )
            .order_by(ExperimentResponseDefinition.id)
            .with_for_update(read=True)
        ).scalars()
    }
    ordered_versions = []
    methods: dict[UUID, MethodName] = {}
    for index, version_id in enumerate(body["spec_version_ids"]):
        version = versions[version_id]
        definition = definitions[version.response_id]
        if definition.retired_at is not None:
            _selection_conflict(f"/spec_version_ids/{index}", "response_retired")
        if latest_spec_version(db, version.response_id).id != version.id:
            _selection_conflict(f"/spec_version_ids/{index}", "response_version_stale")
        spec = ScientificSpecV1.model_validate(version.spec)
        refusal = plan_admission_refusal(plan.registration.plan, spec=spec)
        if refusal is not None:
            _selection_conflict(f"/spec_version_ids/{index}", refusal)
        ordered_versions.append(version)
        methods[version.id] = spec.calculation.method
    dependencies = {
        (run_id, version.id): current_response_dependencies(
            workspace_id=context.workspace_id,
            experiment_id=experiment_id,
            run_id=run_id,
            response_id=version.response_id,
            spec_version_id=version.id,
            spec_digest=version.spec_digest,
            method=methods[version.id],
            run_data_revision=runs[run_id].data_revision,
            catalogue_epoch=epoch,
            plan_registration_id=plan.registration.id,
            plan_digest=plan.registration.plan_digest,
        )
        for run_id in run_ids
        for version in ordered_versions
    }
    matching = matching_response_jobs(
        db,
        context.workspace_id,
        experiment_id,
        [identity.digest for identity in dependencies.values()],
    )
    found = {pair: matching.get(identity.digest) for pair, identity in dependencies.items()}
    pairs = [
        (run_id, version)
        for run_id in run_ids
        for version in ordered_versions
        if (job := found[run_id, version.id]) is None or JOB_TERMINAL.holds(job.state)
    ]
    if refresh:
        current = _current_pairs(
            db, context.workspace_id, experiment_id, runs, ordered_versions, epoch, plan
        )
        pairs = [
            (run_id, version)
            for run_id, version in pairs
            if (run_id, version.id) not in current
            and (
                (job := found[run_id, version.id]) is None
                or job.state == "succeeded"
                or body["retry_failed"]
            )
        ]
    try:
        assert_queue_capacity(db, context.workspace_id, len(pairs))
    except AdmissionRefused as exc:
        raise HTTPException(409, detail=exc.detail) from exc
    batch = ResponseJobBatch(
        id=uuid4(),
        workspace_id=context.workspace_id,
        experiment_id=experiment_id,
        receipt_id=context.receipt_id,
        run_ids=run_ids,
        spec_version_ids=[version.id for version in ordered_versions],
        job_count=len(pairs),
        admission_kind="refresh" if refresh else "recompute",
        expected_record_revision=experiment.record_revision,
        expected_context_revision=experiment.context_revision,
        principal_id=context.actor.id,
        actor_name=context.audit.actor_name,
    )
    db.add(batch)
    db.flush()
    jobs = [NewJob(kind=RESPONSE_JOB_KIND, max_attempts=_MAX_ATTEMPTS) for _ in pairs]
    enqueue_many(db, context, jobs)
    db.add_all(
        ResponseJob(
            id=job.id,
            workspace_id=context.workspace_id,
            experiment_id=experiment_id,
            batch_id=batch.id,
            run_id=run_id,
            response_id=version.response_id,
            spec_version_id=version.id,
            **dependencies[run_id, version.id].job_fields(),
            request_hash=job_request_hash(
                run_id=run_id,
                spec_version_id=version.id,
                spec_digest=version.spec_digest,
                method=methods[version.id],
                implementation_digest=IMPLEMENTATION_DIGEST,
                plan_digest=plan.registration.plan_digest,
            ),
            method=methods[version.id],
            implementation_digest=IMPLEMENTATION_DIGEST,
            plan_registration_id=plan.registration.id,
            plan_digest=plan.registration.plan_digest,
        )
        for job, (run_id, version) in zip(jobs, pairs, strict=True)
    )
    db.flush()
    current = active_plan(db, lock=True)
    if (
        current is None
        or current.registration.id != plan.registration.id
        or current.control_revision != plan.control_revision
    ):
        raise HTTPException(409, detail={"code": "pilot_plan_changed"})
    fence_catalog_epoch(db, epoch)
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(batch.id),
        after={
            "experiment_id": str(experiment_id),
            "receipt_id": str(context.receipt_id),
            "job_count": batch.job_count,
            "admission_kind": batch.admission_kind,
            "run_count": len(run_ids),
            "version_count": len(ordered_versions),
            "plan_registration_id": str(plan.registration.id),
            "plan_digest": plan.registration.plan_digest,
        },
        workspace_id=context.workspace_id,
    )
    return CommandResult(
        202,
        "response_job_batch",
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


def _current_pairs(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    runs: dict[UUID, Run],
    versions: Sequence[ExperimentResponseSpecVersion],
    epoch: int,
    plan: ActivePlan,
) -> set[tuple[UUID, UUID]]:
    response_ids = [version.response_id for version in versions]
    _, responses, specs = _responses(db, workspace_id, experiment_id, response_ids)
    retained = _retained(db, workspace_id, experiment_id, list(runs), response_ids)
    current = set()
    for run_id, run in runs.items():
        for response in responses:
            spec = specs[response.id]
            found = retained.get((run_id, response.id))
            cell = prepared_cell(
                response,
                spec,
                spec,
                run.data_revision,
                epoch,
                plan.registration.id,
                plan.registration.plan_digest,
                found,
                None,
            )
            if cell.freshness == "current":
                current.add((run_id, spec.id))
    return current


def visible_job(
    db: Session, workspace_id: UUID, job_id: UUID, *, lock: bool = False
) -> tuple[ResponseJob, Job]:
    """Load a visible response job and its job row, optionally holding the job row."""
    statement = (
        select(ResponseJob, Job)
        .join(Job, Job.id == ResponseJob.id)
        .where(ResponseJob.workspace_id == workspace_id, ResponseJob.id == job_id)
    )
    if lock:
        statement = statement.with_for_update(of=Job)
    row = db.execute(statement.execution_options(populate_existing=True)).one_or_none()
    if row is None:
        raise workspace_not_found()
    subject, job = row
    return subject, job


def job_etag(job: Job) -> str:
    """Return the public control ETag heartbeats never invalidate."""
    return versioned_etag(JOB_ETAG_KIND, job.id, job.control_revision)


def cancel_job(db: Session, context: CommandContext, job_id: UUID) -> CommandResult:
    """Request cancellation at the expected control revision; terminal jobs are a no-op."""
    _, job = visible_job(db, context.workspace_id, job_id, lock=True)
    etag = job_etag(job)
    if context.request.precondition is None:
        raise PreconditionRequiredError()
    if context.request.precondition != etag:
        raise PreconditionFailedError(current_record_revision=job.control_revision, etag=etag)
    if JOB_TERMINAL.holds(job.state) or job.cancel_requested_at is not None:
        return CommandResult(200, JOB_ETAG_KIND, job.id, job.control_revision, None)
    before = {"state": job.state, "cancel_requested_at": None}
    job = request_cancel(db, context.workspace_id, job_id)
    requested_at = job.cancel_requested_at
    if requested_at is None:
        raise RuntimeError(f"Job {job.id} has no cancel request after cancellation")
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.RESPONSE_JOB,
        target_id=str(job.id),
        before=before,
        after={
            "state": job.state,
            "cancel_requested_at": requested_at.isoformat(),
            "control_revision": str(job.control_revision),
            "receipt_id": str(context.receipt_id),
        },
        workspace_id=context.workspace_id,
    )
    return CommandResult(200, JOB_ETAG_KIND, job.id, job.control_revision, None)
