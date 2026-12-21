"""First-use convention pins and authored analysis plan revisions."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.response_objective import ResponseObjective
from app.kernel.refusals import Refusal, RefusalKind
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import (
    ExperimentAnalysisPlanEquivalenceTarget,
    ExperimentAnalysisPlanResponseLimit,
    ExperimentAnalysisPlanRevision,
)
from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    SampleRole,
)
from app.models.effects_captures import ExperimentAnalysisPlanEffectsPin
from app.schemas.analysis_plans import (
    AnalysisPlanEquivalenceTarget,
    AnalysisPlanFieldChange,
    AnalysisPlanRead,
    AnalysisPlanResponseLimit,
    AnalysisPlanResponseOption,
    AnalysisPlanResultEvidence,
    AnalysisPlanRevise,
    AnalysisPlanRevisionRead,
    AnalysisPlanV1,
    EffectsFactorCodingSuggestion,
    EffectsModelSuggestion,
)
from app.services.analysis_conventions import current_analysis_convention
from app.services.analysis_plan_capture_scope import RevisionCaptureScope, revision_capture_scope
from app.services.analysis_plan_codings import validate_factor_codings
from app.services.analysis_plan_controls import control_changed, saved_control
from app.services.analysis_plan_documents import analysis_plan_document, stage_revision
from app.services.analysis_plan_equivalence import (
    equivalence_options,
    validate_equivalence_targets,
)
from app.services.analysis_plan_limits import validate_response_limits
from app.services.analysis_plan_responses import response_options, validate_response_declarations
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiments import (
    assert_delegated_draft,
    assert_experiment_editable,
    experiment_command_result,
    publish_experiment_change,
    visible_experiment,
)

_EMPTY_ANALYSIS_PLAN = AnalysisPlanV1(schema_version=1)


def _analysis_plan_rows(
    workspace_id: UUID, experiment_id: UUID
) -> Select[ExperimentAnalysisPlanRevision]:
    return select(ExperimentAnalysisPlanRevision).where(
        ExperimentAnalysisPlanRevision.workspace_id == workspace_id,
        ExperimentAnalysisPlanRevision.experiment_id == experiment_id,
    )


def current_analysis_plan(
    db: Session, experiment: Experiment
) -> ExperimentAnalysisPlanRevision | None:
    """Read the latest immutable revision, if the experiment has pinned conventions."""
    return db.scalar(
        _analysis_plan_rows(experiment.workspace_id, experiment.id)
        .order_by(ExperimentAnalysisPlanRevision.revision.desc())
        .limit(1)
    )


@dataclass(frozen=True, slots=True)
class RevisionEvidence:
    scope: RevisionCaptureScope
    captures: dict[UUID, UUID]


type CaptureControl = Callable[[Experiment], RevisionEvidence | None]


def ensure_analysis_plan(
    db: Session,
    experiment: Experiment,
    operation: str,
    *,
    change_id: UUID,
    control_change: RevisionEvidence | None = None,
    document: AnalysisPlanV1 = _EMPTY_ANALYSIS_PLAN,
    convention: AnalysisConventionVersion | None = None,
) -> ExperimentAnalysisPlanRevision:
    """Pin first use or carry declarations forward with a changed design control."""
    current = current_analysis_plan(db, experiment)
    if current is not None:
        if control_change is None:
            return current
        return _append_revision(
            db,
            current,
            AnalysisPlanRevise(document=analysis_plan_document(current)),
            change_id,
            control_change,
        )
    convention = convention or current_analysis_convention(db)
    values = document.model_dump(mode="json")
    row = ExperimentAnalysisPlanRevision(
        id=uuid4(),
        workspace_id=experiment.workspace_id,
        experiment_id=experiment.id,
        revision=1,
        document_digest=canonical_digest(values, ARTIFACT_V1),
        convention_version_id=convention.id,
        cause="first_use",
        first_use_operation=operation,
        after_results=False,
        results_evidence={},
        correction=False,
        change_id=change_id,
    )
    stage_revision(db, row, document)
    return row


@dataclass(frozen=True, slots=True)
class AnalysisPlanUpdate:
    """Validated revision values and the earlier evidence the revision would retain."""

    current: ExperimentAnalysisPlanRevision | None
    latest_convention: AnalysisConventionVersion
    convention_id: UUID
    document_digest: str
    responses: dict[UUID, AnalysisPlanResponseOption]
    scope: RevisionCaptureScope


def read_analysis_plan_update(
    db: Session, experiment: Experiment, body: AnalysisPlanRevise
) -> AnalysisPlanUpdate | None:
    """Validate a proposed revision and read its capture scope, or recognize a no-op."""
    if body.correction and not (body.correction_evidence or "").strip():
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_correction_evidence_required",
            message="A correction requires evidence.",
        )
    current = current_analysis_plan(db, experiment)
    latest_convention = current_analysis_convention(db)
    if body.convention_version is not None and body.convention_version != latest_convention.version:
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_convention_version_not_current",
            message="Only the current convention version can be adopted.",
            current_convention_version=latest_convention.version,
        )

    validate_factor_codings(db, experiment, body.document)
    before = analysis_plan_document(current) if current is not None else _EMPTY_ANALYSIS_PLAN
    target_values = body.document.equivalence_targets
    limits = body.document.response_limits
    ids = {item.response_id for item in (*target_values, *limits, *before.response_limits)}
    responses = response_options(db, experiment.workspace_id, experiment.id, ids=ids) if ids else {}
    validate_response_declarations(body.document, before, responses)
    validate_equivalence_targets(
        db, experiment.workspace_id, experiment.id, body.document, responses
    )
    validate_response_limits(limits, responses)
    digest = canonical_digest(body.document.model_dump(mode="json"), ARTIFACT_V1)
    pinned_id = current.convention_version_id if current is not None else latest_convention.id
    new_convention_id = latest_convention.id if body.convention_version is not None else pinned_id
    before_digest = (
        current.document_digest
        if current is not None
        else canonical_digest(_EMPTY_ANALYSIS_PLAN.model_dump(mode="json"), ARTIFACT_V1)
    )
    if digest == before_digest and new_convention_id == pinned_id:
        return None

    scope = revision_capture_scope(
        db,
        experiment,
        before,
        body.document,
        responses,
        same_convention=new_convention_id == pinned_id,
    )
    return AnalysisPlanUpdate(
        current, latest_convention, new_convention_id, digest, responses, scope
    )


def revise_analysis_plan(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    capture_effects: Callable[[Experiment, RevisionCaptureScope], dict[UUID, UUID]],
) -> CommandResult:
    """Save a changed analysis plan and record the results available when it was authored."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_delegated_draft(experiment, context.actor)
    assert_experiment_editable(experiment, context.request.precondition)

    body = AnalysisPlanRevise.model_validate(context.request.body)
    update = read_analysis_plan_update(db, experiment, body)
    if update is None:
        return experiment_command_result(experiment)

    captures = capture_effects(experiment, update.scope)
    change_id = uuid4()
    current = update.current or ensure_analysis_plan(
        db,
        experiment,
        context.request.operation,
        change_id=change_id,
        convention=update.latest_convention,
    )
    pinned_version = db.scalars(
        select(AnalysisConventionVersion.version).where(
            AnalysisConventionVersion.id == current.convention_version_id
        )
    ).one()
    new_version = (
        update.latest_convention.version if body.convention_version is not None else pinned_version
    )
    revised = _append_revision(
        db, current, body, change_id, RevisionEvidence(update.scope, captures), update
    )
    return publish_experiment_change(
        db,
        context,
        experiment,
        {
            "analysis_plan": {
                "revision": current.revision,
                "document": current.document,
                "convention_version": pinned_version,
            }
        },
        {
            "analysis_plan": {
                "revision": revised.revision,
                "document": revised.document,
                "convention_version": new_version,
            }
        },
        change_id=change_id,
        reason=body.reason,
    )


def _append_revision(
    db: Session,
    current: ExperimentAnalysisPlanRevision,
    body: AnalysisPlanRevise,
    change_id: UUID,
    retained: RevisionEvidence,
    update: AnalysisPlanUpdate | None = None,
) -> ExperimentAnalysisPlanRevision:
    evidence = retained.scope.evidence
    scales = (
        {key: item.scale for key, item in update.responses.items()}
        if update is not None
        else {
            item.response_id: item.analysis_scale
            for item in (*current.equivalence_targets, *current.response_limits)
        }
    )
    previous_targets = {
        AnalysisPlanEquivalenceTarget.model_validate(item, from_attributes=True): item.after_results
        for item in current.equivalence_targets
    }
    previous_limits = {
        AnalysisPlanResponseLimit.model_validate(item, from_attributes=True): item.after_results
        for item in current.response_limits
    }
    revised = ExperimentAnalysisPlanRevision(
        id=uuid4(),
        workspace_id=current.workspace_id,
        experiment_id=current.experiment_id,
        revision=current.revision + 1,
        document_digest=update.document_digest if update is not None else current.document_digest,
        convention_version_id=update.convention_id
        if update is not None
        else current.convention_version_id,
        cause="revision",
        after_results=bool(evidence),
        results_evidence=evidence,
        correction=body.correction,
        correction_evidence=body.correction_evidence if body.correction else None,
        reason=body.reason,
        change_id=change_id,
    )
    stage_revision(
        db,
        revised,
        body.document,
        [
            ExperimentAnalysisPlanEquivalenceTarget(
                **item.model_dump(),
                plan_revision_id=revised.id,
                workspace_id=current.workspace_id,
                experiment_id=current.experiment_id,
                analysis_scale=scales[item.response_id],
                after_results=previous_targets.get(item, str(item.response_id) in evidence),
            )
            for item in body.document.equivalence_targets
        ],
        tuple(
            ExperimentAnalysisPlanEffectsPin(
                plan_revision_id=revised.id,
                experiment_id=current.experiment_id,
                workspace_id=current.workspace_id,
                response_id=response_id,
                capture_id=capture_id,
            )
            for response_id, capture_id in retained.captures.items()
        ),
        limits=tuple(
            ExperimentAnalysisPlanResponseLimit(
                **item.model_dump(),
                plan_revision_id=revised.id,
                workspace_id=current.workspace_id,
                experiment_id=current.experiment_id,
                analysis_scale=scales[item.response_id],
                after_results=previous_limits.get(item, str(item.response_id) in evidence),
            )
            for item in body.document.response_limits
        ),
    )
    return revised


def _missing_declarations(
    db: Session, workspace_id: UUID, experiment_id: UUID, current: AnalysisPlanRevisionRead | None
) -> list[Literal["primary_question"]]:
    if current is not None and current.document.primary_question is not None:
        return []
    control = select(ExperimentDesignUnit.id).where(
        ExperimentDesignUnit.workspace_id == workspace_id,
        ExperimentDesignUnit.experiment_id == experiment_id,
        ExperimentDesignUnit.retired_at.is_(None),
        ExperimentDesignUnit.sample_role == SampleRole.CONTROL,
    )
    optimizing = select(ExperimentResponseDefinition.id).where(
        ExperimentResponseDefinition.workspace_id == workspace_id,
        ExperimentResponseDefinition.experiment_id == experiment_id,
        ExperimentResponseDefinition.retired_at.is_(None),
        ExperimentResponseDefinition.is_primary.is_(True),
        ExperimentResponseDefinition.objective.in_(
            [ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE]
        ),
    )
    return (
        ["primary_question"]
        if db.scalar(select(control.exists() & optimizing.exists())) is True
        else []
    )


def _revision_read(
    row: ExperimentAnalysisPlanRevision,
    version: int,
    previous: ExperimentAnalysisPlanRevision | None,
    before_version: int | None,
    change: ExperimentChange | None,
) -> AnalysisPlanRevisionRead:
    document = analysis_plan_document(row)
    after = document.model_dump(mode="json")
    before = (
        analysis_plan_document(previous).model_dump(mode="json") if previous is not None else {}
    )
    fields = [
        AnalysisPlanFieldChange(
            path=f"/document/{key}", before=before.get(key), after=after.get(key)
        )
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    ]
    control = saved_control(row)
    prior = saved_control(previous) if previous is not None else None
    if (
        control is not None
        and previous is not None
        and (prior is None or control_changed(prior, control))
    ):
        fields.append(
            AnalysisPlanFieldChange(
                path="/control",
                before=prior.model_dump(mode="json") if prior else None,
                after=control.model_dump(mode="json"),
            )
        )
    if before_version != version:
        fields.append(
            AnalysisPlanFieldChange(
                path="/convention_version", before=before_version, after=version
            )
        )
    return AnalysisPlanRevisionRead(
        id=row.id,
        revision=row.revision,
        document=document,
        control=control,
        document_digest=row.document_digest,
        convention_version=version,
        cause=row.cause,
        first_use_operation=row.first_use_operation,
        after_results=row.after_results,
        results_evidence={
            UUID(key): AnalysisPlanResultEvidence.model_validate(value)
            for key, value in row.results_evidence.items()
        },
        effects_captures={pin.response_id: pin.capture_id for pin in row.effects_pins},
        correction=row.correction,
        correction_evidence=row.correction_evidence,
        reason=row.reason,
        changed_fields=fields,
        actor=change.actor_name if change is not None else "system",
        actor_principal_id=change.actor_principal_id if change is not None else None,
        created_at=row.created_at,
    )


def read_analysis_plan(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    *,
    limit: int,
    offset: int,
    effects_model_suggestion: EffectsModelSuggestion | None,
    effects_factor_coding_suggestions: list[EffectsFactorCodingSuggestion],
) -> AnalysisPlanRead:
    """Read the current pin and a page with deltas from each row's predecessor."""
    row = ExperimentAnalysisPlanRevision
    previous = aliased(row)
    previous_convention = aliased(AnalysisConventionVersion)
    rows = _analysis_plan_rows(workspace_id, experiment_id)
    total = db.execute(select(func.count()).select_from(rows.subquery())).scalar_one()
    query = (
        rows.add_columns(
            AnalysisConventionVersion.version,
            previous,
            previous_convention.version,
            ExperimentChange,
        )
        .options(
            selectinload(row.effects_pins),
            selectinload(row.factor_codings),
            selectinload(previous.factor_codings),
            selectinload(row.equivalence_targets),
            selectinload(previous.equivalence_targets),
            selectinload(row.response_limits),
            selectinload(previous.response_limits),
        )
        .join(AnalysisConventionVersion, AnalysisConventionVersion.id == row.convention_version_id)
        .outerjoin(
            previous,
            (previous.experiment_id == row.experiment_id)
            & (previous.workspace_id == row.workspace_id)
            & (previous.revision == row.revision - 1),
        )
        .outerjoin(previous_convention, previous_convention.id == previous.convention_version_id)
        .outerjoin(ExperimentChange, ExperimentChange.id == row.change_id)
        .order_by(row.revision.desc())
    )
    revisions = [_revision_read(*item) for item in db.execute(query.offset(offset).limit(limit))]
    current = revisions[0] if not offset and revisions else None
    if offset and total:
        current = _revision_read(*db.execute(query.limit(1)).one())
    return AnalysisPlanRead(
        current=current,
        current_convention_version=current_analysis_convention(db).version,
        missing_declarations=_missing_declarations(db, workspace_id, experiment_id, current),
        effects_model_suggestion=effects_model_suggestion,
        effects_factor_coding_suggestions=effects_factor_coding_suggestions,
        equivalence_factors=equivalence_options(db, workspace_id, experiment_id),
        response_options=list(response_options(db, workspace_id, experiment_id).values()),
        revisions=revisions,
        total=total,
        limit=limit,
        offset=offset,
    )
