"""Retained scalar declarations whose only owner is one run."""

from time import monotonic
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES, PREVIEW_POLICY
from app.core.clock import database_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes, canonical_digest
from app.core.response_job_status import QUANTITY_JOB_KIND
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AssayResult,
    AuditAction,
    Job,
    MeasurementType,
    Run,
    RunQuantity,
    ScientificInputManifest,
    TargetType,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.response_templates import HARVEST_TITER
from app.schemas.retained_inputs import RetainedManifestContext, ScalarSnapshotContext
from app.schemas.run_quantities import (
    DeclareQuantity,
    EditQuantity,
    QuantityCommand,
    QuantityPreview,
    QuantityPublication,
    QuantityRead,
    QuantityValue,
    RemoveQuantity,
)
from app.schemas.scientific_specs import ScientificSpecV1, SpecInput, dimensionless_pointer
from app.services.audit import stage_required_audit
from app.services.balance.retained import ResponsePlanAdmission
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_responses import event_window_authoring_issue
from app.services.growth_suggestion import doubling_time
from app.services.jobs import NewJob, enqueue
from app.services.pilot_catalogue_plans import require_current_plan_catalogue
from app.services.pilot_plan_selection import active_plan
from app.services.response_dependencies import (
    ConsumedDependencies,
    CurrentCellInputs,
    CurrentResponseDigests,
    stale_reasons,
)
from app.services.response_implementations import response_implementation_digests
from app.services.response_input_digests import ResponseInputDigests
from app.services.response_preview import (
    check_bound_instances,
    preview_refusal,
    storage_refusal_code,
)
from app.services.retained_execution import (
    PREVIEW_LOCK_MS,
    PREVIEW_ROW_LIMIT,
    PREVIEW_STATEMENT_MS,
    SnapshotBudget,
    _stream_scalar_snapshot,
)
from app.services.retained_storage import RetainedStorageError
from app.services.run_commands import locked_run, visible_run
from app.services.scientific_admission import (
    AdmissionRefused,
    assert_queue_capacity,
    lock_workspace_control,
)
from app.services.scientific_catalog import (
    harvest_titer_metric,
    locked_catalog_epoch,
    read_catalog_epoch,
)
from app.services.upload_storage import resolve_upload_storage_dir


def _check_method(db: Session, run: Run, given: SpecInput) -> None:
    selection = given.acquisition_selection
    if given.source_kind != "assay_results" or given.assay_method is not None:
        return
    query = select(AssayResult.method).where(
        AssayResult.run_id == run.id, AssayResult.measurement_type_id == given.metric_id
    )
    if selection.policy == "explicit_per_run:v1":
        ids = [b.acquisition_id for b in selection.bindings if b.run_id == run.id]
        query = query.where(AssayResult.acquisition_id.in_(ids))
    if len(db.scalars(query.distinct().limit(2)).all()) > 1:
        raise Refusal(
            RefusalKind.INVALID,
            "ambiguous_assay_method",
            message="This acquisition contains several assay methods. Choose one method.",
        )


def _pins(
    db: Session, run: Run, spec: ScientificSpecV1, *, lock: bool
) -> tuple[UUID, int, str, str, str]:
    def same_run(bound: UUID) -> None:
        if bound != run.id:
            raise NotVisible()

    check_bound_instances(db, spec, same_run)
    _check_method(db, run, spec.input)
    if spec.selection.window == HARVEST_TITER.window and spec.input.titer_basis is not None:
        metric = select(harvest_titer_metric()).where(MeasurementType.id == spec.input.metric_id)
        if db.scalar(metric.with_for_update(read=True) if lock else metric) is not True:
            raise Refusal(
                RefusalKind.INVALID,
                "response_quantity_mismatch",
                message="A harvest titer requires a product titer metric.",
            )
    if run.status == ARCHIVED_RUN_STATUS:
        raise Refusal(RefusalKind.CONFLICT, "run_archived")
    if dimensionless_pointer(spec) is not None:
        raise Refusal(RefusalKind.INVALID, "dimensionless_unsupported")
    issue = event_window_authoring_issue(db, run.workspace_id, spec, "/spec")
    if issue is not None:
        raise Refusal(RefusalKind.INVALID, issue["code"], detail_fields=issue)
    plan = active_plan(db, lock=lock)
    if plan is None:
        raise Refusal(
            RefusalKind.CONFLICT,
            "pilot_plan_missing",
            message="Ask an administrator to activate a reviewed catalog plan.",
        )
    registration = plan.registration
    epoch = read_catalog_epoch(db)
    require_current_plan_catalogue(db, registration, epoch)
    admission = ResponsePlanAdmission(db, registration.plan)
    refusal = admission.spec_refusal(spec)
    if refusal:
        raise Refusal(RefusalKind.CONFLICT, refusal[0])
    evaluator, resolver = response_implementation_digests(spec.calculation.method)
    review = canonical_digest(
        [
            str(run.id),
            run.data_revision,
            spec.model_dump(mode="json"),
            str(registration.id),
            epoch,
            evaluator,
            resolver,
        ],
        ASCII_COMPACT_FINITE,
    )
    return registration.id, epoch, evaluator, resolver, review


def _value(snapshot: ScalarSnapshotContext) -> QuantityValue:
    return QuantityValue(
        spec=snapshot.spec,
        metric=str(snapshot.metric["name"]),
        acquisition=snapshot.acquisition,
        doubling_time_hours=doubling_time(snapshot.result.value)
        if snapshot.spec.calculation.method == "rate:v1"
        and snapshot.spec.calculation.parameters.fit == "log_linear"
        else None,
        window=snapshot.window,
        result=snapshot.result,
        interval=rate_interval(snapshot.result),
        unit=next(
            (unit.symbol for unit in snapshot.units if unit.id == snapshot.spec.output.unit_id),
            None,
        ),
        resolver_exclusions=dict(snapshot.resolver_exclusions),
    )


def preview_quantity(
    db: Session, workspace_id: UUID, run_id: UUID, spec: ScientificSpecV1
) -> QuantityPreview:
    run = visible_run(db, workspace_id, run_id)
    registration, _, _, _, review = _pins(db, run, spec, lock=False)
    seconds = PREVIEW_POLICY.wall_deadline_seconds
    deadline = monotonic() + seconds

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise preview_refusal("preview_deadline_exceeded")

    try:
        snapshot = _stream_scalar_snapshot(
            db,
            workspace_id=workspace_id,
            run_id=run_id,
            spec=spec,
            catalogue_plan=registration,
            storage_root=resolve_upload_storage_dir(),
            checkpoint=checkpoint,
            budget=SnapshotBudget(
                seconds, PREVIEW_STATEMENT_MS, PREVIEW_LOCK_MS, PREVIEW_ROW_LIMIT, True
            ),
            writer=None,
        )
    except RetainedStorageError as exc:
        raise preview_refusal(storage_refusal_code(exc)) from exc
    return QuantityPreview(
        data_revision=str(run.data_revision), review=review, value=_value(snapshot.context)
    )


def write_quantity(
    db: Session, ctx: CommandContext, run_id: UUID, body: QuantityCommand
) -> CommandResult:
    run = locked_run(db, ctx, run_id)
    if run.status == ARCHIVED_RUN_STATUS:
        raise Refusal(RefusalKind.CONFLICT, "run_archived")
    live = select(RunQuantity).where(
        RunQuantity.workspace_id == ctx.workspace_id,
        RunQuantity.run_id == run_id,
        RunQuantity.closed_at.is_(None),
    )
    previous = None
    if isinstance(body, DeclareQuantity):
        if len(db.scalars(live).all()) >= 12:
            raise Refusal(
                RefusalKind.CONFLICT,
                "quantity_limit",
                message="Remove one of the 12 quantities before adding another.",
            )
    else:
        previous = db.scalar(live.where(RunQuantity.id == body.current_job_id).with_for_update())
        if previous is None:
            raise NotVisible()
        previous.closed_at = database_now(db)
        db.flush()
    after = {"action": body.action}
    if not isinstance(body, RemoveQuantity):
        if isinstance(body, (DeclareQuantity, EditQuantity)):
            name, spec = body.name, body.spec
            selection = (
                body.selection.model_dump(mode="json") if body.selection is not None else None
            )
        else:
            assert previous is not None
            name, spec = previous.name, ScientificSpecV1.model_validate(previous.spec)
            selection = db.get_one(Job, previous.id).payload.get("selection")
        if db.scalar(live.where(func.lower(RunQuantity.name) == func.lower(name))) is not None:
            raise Refusal(
                RefusalKind.CONFLICT, "quantity_name_taken", message="Choose another quantity name."
            )
        lock_workspace_control(db, ctx.workspace_id)
        try:
            assert_queue_capacity(db, ctx.workspace_id, 1)
        except AdmissionRefused as exc:
            raise Refusal(RefusalKind.CONFLICT, exc.code, detail_fields=exc.detail) from exc
        plan, epoch, evaluator, resolver, review = _pins(db, run, spec, lock=True)
        if (
            isinstance(body, (DeclareQuantity, EditQuantity)) and body.review != review
        ) or locked_catalog_epoch(db) != epoch:
            raise Refusal(
                RefusalKind.CONFLICT,
                "quantity_review_changed",
                message="The inputs changed. Preview the quantity again.",
            )
        job_id = enqueue(
            db,
            ctx,
            NewJob(
                kind=QUANTITY_JOB_KIND,
                payload={"selection": selection},
                max_attempts=FAMILY_POLICIES["response"].max_attempts,
            ),
        )
        db.add(
            RunQuantity(
                id=job_id,
                workspace_id=ctx.workspace_id,
                run_id=run.id,
                quantity_id=previous.quantity_id if previous is not None else job_id,
                spec_version_id=previous.spec_version_id
                if previous is not None and body.action == "recompute"
                else job_id,
                name=name,
                spec=spec.model_dump(mode="json"),
                method=spec.calculation.method,
                run_data_revision=run.data_revision,
                catalogue_epoch=epoch,
                plan_registration_id=plan,
                implementation_digest=evaluator,
                resolver_implementation_digest=resolver,
            )
        )
        after.update(job_id=str(job_id), name=name)
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run.id),
        before={"quantity_job": str(previous.id)} if previous is not None else None,
        after={"quantity": after},
        workspace_id=ctx.workspace_id,
    )
    return CommandResult(200, "run", run.id, run.data_revision, None)


def _publication(
    db: Session, run: Run, current: RunQuantity, digests: CurrentResponseDigests
) -> QuantityPublication | None:
    row = db.execute(
        select(RunQuantity, AnalysisRun, AnalysisResult, ScientificInputManifest.context)
        .join_from(RunQuantity, Job, RunQuantity.id == Job.id)
        .join_from(RunQuantity, AnalysisRun, RunQuantity.analysis_run_id == AnalysisRun.id)
        .join_from(RunQuantity, AnalysisResult, RunQuantity.analysis_result_id == AnalysisResult.id)
        .join_from(
            AnalysisRun,
            ScientificInputManifest,
            AnalysisRun.input_manifest_id == ScientificInputManifest.id,
        )
        .where(
            RunQuantity.quantity_id == current.quantity_id,
            RunQuantity.run_id == run.id,
            RunQuantity.workspace_id == run.workspace_id,
        )
        .order_by(Job.enqueue_order.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    previous, analysis, result, context = row
    snapshot = RetainedManifestContext.model_validate_json(
        canonical_bytes(context, ASCII_COMPACT_FINITE)
    )
    consumed = ConsumedDependencies(
        previous.spec_version_id,
        run.workspace_id,
        run.id,
        1,
        previous.method,
        previous.implementation_digest,
        previous.resolver_implementation_digest,
        previous.run_data_revision,
        previous.catalogue_epoch,
        previous.plan_registration_id,
        ResponseInputDigests(result.catalogue_digest, result.plan_approval_digest),
    )
    digests.specs[previous.spec_version_id] = snapshot.spec
    reasons = stale_reasons(
        consumed,
        CurrentCellInputs(
            current.spec_version_id, 1, current.method, run.data_revision, digests.inputs(consumed)
        ),
    )
    assert analysis.input_manifest_id is not None
    return QuantityPublication(
        analysis_run_id=analysis.id,
        analysis_result_id=result.id,
        manifest_id=analysis.input_manifest_id,
        computed_at=analysis.created_at,
        stale_reasons=reasons,
        value=_value(snapshot),
    )


def read_quantities(db: Session, workspace_id: UUID, run_id: UUID) -> list[QuantityRead]:
    run = visible_run(db, workspace_id, run_id)
    rows = db.execute(
        select(RunQuantity, Job)
        .join(Job, RunQuantity.id == Job.id)
        .where(
            RunQuantity.run_id == run.id,
            RunQuantity.workspace_id == workspace_id,
            RunQuantity.closed_at.is_(None),
        )
        .order_by(RunQuantity.name)
    ).all()
    if not rows:
        return []
    plan = active_plan(db)
    digests = CurrentResponseDigests(
        db,
        read_catalog_epoch(db),
        plan.registration.id if plan else None,
        plan.registration.plan if plan else None,
    )
    return [
        QuantityRead(
            id=item.quantity_id,
            name=item.name,
            spec=ScientificSpecV1.model_validate(item.spec),
            job_id=job.id,
            selection=job.payload.get("selection"),
            state=job.state,
            failure=job.error_code,
            published=_publication(db, run, item, digests),
        )
        for item, job in rows
    ]
