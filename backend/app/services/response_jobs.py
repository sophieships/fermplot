"""All-or-nothing admission for response recompute and refresh."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import workspace_not_found
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.core.job_status import JOB_TERMINAL, JobState
from app.core.response_job_status import RESPONSE_JOB_KIND, system_retryable_response_failure
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.models.domain import (
    AuditAction,
    Experiment,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    ResponseJob,
    ResponseJobBatch,
    Run,
    TargetType,
    experiment_editable,
)
from app.models.experiments import experiment_allows_system_refresh
from app.schemas.experiment_responses import RESPONSE_SPEC
from app.services.audit import stage_required_audit
from app.services.balance.retained.plan_admission import ResponsePlanAdmission
from app.services.command_receipts import (
    CommandContext,
    CommandHandler,
    CommandRequest,
    CommandResult,
    ExperimentResultReference,
)
from app.services.experiments import assert_experiment_revision, visible_experiment
from app.services.jobs import NewJob, enqueue_many
from app.services.pilot_catalogue_plans import (
    ActivePlan,
    active_plan,
    changed_plan_rows,
)
from app.services.prepared_cells import prepared_cell
from app.services.prepared_study import _responses, _retained
from app.services.response_dependencies import (
    CurrentCellInputs,
    CurrentResponseDigests,
    MatchingResponseJob,
    ResponseDependencies,
    current_response_dependencies,
    matching_response_jobs,
    published_results,
    system_result_is_stale,
)
from app.services.response_spec_versions import latest_spec_version
from app.services.scientific_admission import (
    AdmissionRefused,
    assert_queue_capacity,
    lock_workspace_control,
)
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch

_MAX_ATTEMPTS = FAMILY_POLICIES["response"].max_attempts
_MAX_SYSTEM_ATTEMPTS = 3
type AdmissionMode = Literal["recompute", "refresh", "system"]
type ResponsePair = tuple[UUID, UUID]


@dataclass(frozen=True)
class _Admission:
    experiment: Experiment
    plan: ActivePlan
    epoch: int
    run_ids: list[UUID]
    versions: list[ExperimentResponseSpecVersion]
    pairs: list[tuple[UUID, ExperimentResponseSpecVersion]]
    dependencies: dict[ResponsePair, ResponseDependencies]
    matching: dict[str, MatchingResponseJob]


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
    db: Session, workspace_id: UUID, experiment_id: UUID, body: Mapping[str, Any]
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
    return _admit_jobs(db, context, experiment_id, mode="recompute")


def admit_refresh(db: Session, context: CommandContext, experiment_id: UUID) -> CommandResult:
    """Admit only needed dependencies, preserving matching current, live and failed work."""
    return _admit_jobs(db, context, experiment_id, mode="refresh")


def prepare_system_refresh(
    db: Session, workspace_id: UUID, experiment_id: UUID, request: CommandRequest
) -> tuple[str, CommandHandler]:
    """Freeze the system selection and its receipt key under the admission locks."""
    admission = _prepare_admission(db, workspace_id, experiment_id, request, mode="system")
    live_person_jobs = {
        digest: str(job.id)
        for digest, job in admission.matching.items()
        if job.credential_kind != "system" and not JOB_TERMINAL.holds(job.state)
    }
    failed_system_jobs = {
        digest: str(job.last_failed_job_id)
        for digest, job in admission.matching.items()
        if job.last_failed_job_id is not None
    }
    key = canonical_digest(
        {
            "request": request.request_hash,
            "pairs": [
                [digest, live_person_jobs.get(digest) or failed_system_jobs.get(digest)]
                for digest in (identity.digest for identity in admission.dependencies.values())
            ],
        },
        ASCII_COMPACT,
    )
    return key, partial(_enqueue_jobs, db, admission=admission, mode="system")


def _admit_jobs(
    db: Session, context: CommandContext, experiment_id: UUID, *, mode: AdmissionMode
) -> CommandResult:
    admission = _prepare_admission(
        db, context.workspace_id, experiment_id, context.request, mode=mode
    )
    return _enqueue_jobs(db, context, admission=admission, mode=mode)


def _prepare_admission(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    request: CommandRequest,
    *,
    mode: AdmissionMode,
) -> _Admission:
    body = request.body
    versions = _spec_versions(db, workspace_id, experiment_id, body["spec_version_ids"])
    plan = active_plan(db)
    if plan is None:
        raise HTTPException(409, detail={"code": "pilot_plan_inactive"})
    epoch = read_catalog_epoch(db)
    changed_rows = changed_plan_rows(db, plan.registration, epoch)
    if changed_rows is not None:
        detail = (
            {"changed_rows": changed_rows} if changed_rows else {"reason": "registration_required"}
        )
        raise HTTPException(409, detail={"code": "pilot_plan_stale", **detail})
    lock_workspace_control(db, workspace_id)
    experiment = visible_experiment(db, workspace_id, experiment_id, lock=True)
    if mode == "system":
        eligible = experiment_allows_system_refresh(experiment.status)
    else:
        assert_experiment_revision(experiment, request.precondition)
        eligible = experiment_editable(experiment.status)
    if not eligible:
        raise HTTPException(409, detail={"code": "experiment_not_editable"})
    run_ids = [UUID(value) for value in body["run_ids"]]
    runs = {
        row.id: row
        for row in db.execute(
            select(Run)
            .where(Run.workspace_id == workspace_id, Run.id.in_(run_ids))
            .order_by(Run.id)
            .with_for_update(read=True, key_share=True)
        ).scalars()
    }
    if len(runs) != len(run_ids):
        raise workspace_not_found()
    references = set(
        db.execute(
            select(ExperimentReferenceRun.run_id).where(
                ExperimentReferenceRun.workspace_id == workspace_id,
                ExperimentReferenceRun.experiment_id == experiment_id,
                ExperimentReferenceRun.removed_at.is_(None),
                ExperimentReferenceRun.run_id.in_(run_ids),
            )
        ).scalars()
    )
    for index, run_id in enumerate(run_ids):
        run = runs[run_id]
        if run.status == ARCHIVED_RUN_STATUS:
            refusal = "run_archived"
        elif run.experiment_id != experiment_id and run.id not in references:
            refusal = "run_not_in_study"
        else:
            continue
        if mode != "system":
            _selection_conflict(f"/run_ids/{index}", refusal)
        del runs[run_id]
    ordered_versions = [versions[version_id] for version_id in body["spec_version_ids"]]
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
    eligible_versions = []
    approval = ResponsePlanAdmission(db, plan.registration.plan)
    specs = {}
    for index, version in enumerate(ordered_versions):
        pointer = f"/spec_version_ids/{index}"
        definition = definitions[version.response_id]
        if definition.retired_at is not None:
            refusal = "response_retired"
        elif latest_spec_version(db, version.response_id).id != version.id:
            refusal = "response_version_stale"
        else:
            spec = RESPONSE_SPEC.validate_python(version.spec)
            specs[version.id] = spec
            issue = approval.spec_refusal(spec)
            refusal = issue[0] if issue else None
            if issue and issue[1] is not None:
                pointer += f"/inputs/{issue[1]}"
        if refusal is None:
            eligible_versions.append(version)
        elif mode != "system":
            _selection_conflict(pointer, refusal)
    eligible = set()
    for run_index, run_id in enumerate(run_ids):
        if run_id not in runs:
            continue
        for version in eligible_versions:
            key = approval.run_refusal(workspace_id, run_id, specs[version.id])
            if key is None:
                eligible.add((run_id, version.id))
            elif mode != "system":
                _selection_conflict(
                    f"/run_ids/{run_index}/inputs/{key}", "run_fact_metric_unapproved"
                )
    dependencies = {
        (run_id, version.id): current_response_dependencies(
            workspace_id=workspace_id,
            experiment_id=experiment_id,
            run_id=run_id,
            response_id=version.response_id,
            spec_version_id=version.id,
            spec_digest=version.spec_digest,
            method=version.method,
            run_data_revision=runs[run_id].data_revision,
            catalogue_epoch=epoch,
            plan_registration_id=plan.registration.id,
            plan_digest=plan.registration.plan_digest,
        )
        for run_id in run_ids
        for version in eligible_versions
        if (run_id, version.id) in eligible
    }
    matching = matching_response_jobs(
        db,
        workspace_id,
        experiment_id,
        [identity.digest for identity in dependencies.values()],
        for_system=mode == "system",
    )
    found = {pair: matching.get(identity.digest) for pair, identity in dependencies.items()}
    pairs = [
        (run_id, version)
        for run_id in run_ids
        for version in eligible_versions
        if (run_id, version.id) in found
        and ((job := found[run_id, version.id]) is None or JOB_TERMINAL.holds(job.state))
    ]
    if mode == "refresh":
        current = _current_pairs(
            db, workspace_id, experiment_id, runs, eligible_versions, epoch, plan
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
    elif mode == "system":
        stale = _system_stale_pairs(db, workspace_id, runs, eligible_versions, epoch, plan)
        pairs = [
            (run_id, version)
            for run_id, version in pairs
            if (run_id, version.id) in stale and system_job_eligible(found[run_id, version.id])
        ]
    return _Admission(
        experiment, plan, epoch, run_ids, ordered_versions, pairs, dependencies, matching
    )


def system_job_eligible(job: MatchingResponseJob | None) -> bool:
    """Apply the system retry policy to a matching job."""
    return job is None or (
        job.system_attempts < _MAX_SYSTEM_ATTEMPTS
        and (
            job.state == JobState.SUCCEEDED
            or (
                job.state == JobState.FAILED
                and job.credential_kind == "system"
                and system_retryable_response_failure(job.error_code, job.storage_refusal)
            )
        )
    )


def _enqueue_jobs(
    db: Session, context: CommandContext, *, admission: _Admission, mode: AdmissionMode
) -> CommandResult:
    experiment, plan, pairs = admission.experiment, admission.plan, admission.pairs
    experiment_id = experiment.id
    try:
        assert_queue_capacity(db, context.workspace_id, len(pairs), system=mode == "system")
    except AdmissionRefused as exc:
        raise HTTPException(409, detail=exc.detail) from exc
    batch = ResponseJobBatch(
        id=uuid4(),
        workspace_id=context.workspace_id,
        experiment_id=experiment_id,
        receipt_id=context.receipt_id,
        run_ids=admission.run_ids,
        spec_version_ids=[version.id for version in admission.versions],
        job_count=len(pairs),
        admission_kind=mode,
        expected_record_revision=experiment.record_revision,
        expected_context_revision=experiment.context_revision,
        principal_id=context.actor.id,
        actor_name=context.audit.actor_name,
    )
    db.add(batch)
    db.flush()
    jobs = [
        NewJob(kind=RESPONSE_JOB_KIND, max_attempts=1 if mode == "system" else _MAX_ATTEMPTS)
        for _ in pairs
    ]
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
            **admission.dependencies[run_id, version.id].job_fields(),
            request_hash=job_request_hash(
                run_id=run_id,
                spec_version_id=version.id,
                spec_digest=version.spec_digest,
                method=version.method,
                implementation_digest=admission.dependencies[
                    run_id, version.id
                ].evaluator_implementation_digest,
                plan_digest=plan.registration.plan_digest,
            ),
            method=version.method,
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
    fence_catalog_epoch(db, admission.epoch)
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
            "run_count": len(admission.run_ids),
            "version_count": len(admission.versions),
            "plan_registration_id": str(plan.registration.id),
            "plan_digest": plan.registration.plan_digest,
            **({"cause": context.request.body["cause"]} if mode == "system" else {}),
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


def _system_stale_pairs(
    db: Session,
    workspace_id: UUID,
    runs: dict[UUID, Run],
    versions: Sequence[ExperimentResponseSpecVersion],
    epoch: int,
    plan: ActivePlan,
) -> set[tuple[UUID, UUID]]:
    published = published_results(
        db, workspace_id, [version.response_id for version in versions], runs
    )
    digests = CurrentResponseDigests(db, epoch, plan.registration.id, plan.registration.plan)
    stale = set()
    for version in versions:
        for run_id, run in runs.items():
            result = published.get((version.response_id, run_id))
            if result is None:
                continue
            if system_result_is_stale(
                result.consumed,
                CurrentCellInputs(
                    spec_version_id=version.id,
                    spec_version=version.version,
                    method=version.method,
                    run_data_revision=run.data_revision,
                    input_digests=digests.inputs(result.consumed),
                ),
            ):
                stale.add((run_id, version.id))
    return stale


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
    digests = CurrentResponseDigests(db, epoch, plan.registration.id, plan.registration.plan)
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
                digests.inputs(found.consumed) if found else None,
                found,
                None,
            )
            if cell.freshness == "current":
                current.add((run_id, spec.id))
    return current
