"""First-use convention pins and authored analysis plan revisions."""

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.response_objective import ResponseObjective
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import (
    ExperimentAnalysisPlanEquivalenceTarget,
    ExperimentAnalysisPlanFactorCoding,
    ExperimentAnalysisPlanRevision,
)
from app.models.domain import (
    ConditionAssignment,
    DesignRole,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    FactorDefinition,
    FactorKind,
    SampleRole,
)
from app.models.effects_captures import ExperimentAnalysisPlanEffectsPin
from app.schemas.analysis_plans import (
    AnalysisPlanEquivalenceTarget,
    AnalysisPlanFactorCoding,
    AnalysisPlanFieldChange,
    AnalysisPlanRead,
    AnalysisPlanResultEvidence,
    AnalysisPlanRevise,
    AnalysisPlanRevisionRead,
    AnalysisPlanV1,
    EffectsFactorCodingSuggestion,
    EffectsModelSuggestion,
)
from app.services.analysis_conventions import current_analysis_convention
from app.services.analysis_plan_equivalence import (
    equivalence_options,
    planned_conditions,
    validate_equivalence_targets,
)
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiments import (
    assert_delegated_draft,
    assert_experiment_editable,
    experiment_command_result,
    publish_experiment_change,
    visible_experiment,
)

_EMPTY_ANALYSIS_PLAN = AnalysisPlanV1(schema_version=1)
_CHILD_FIELDS = {"factor_codings", "equivalence_targets"}


def _analysis_plan_rows(
    workspace_id: UUID, experiment_id: UUID
) -> Select[tuple[ExperimentAnalysisPlanRevision]]:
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


def analysis_plan_document(row: ExperimentAnalysisPlanRevision) -> AnalysisPlanV1:
    """Assemble the canonical document from the revision and its child rows."""
    return AnalysisPlanV1.model_validate(
        {
            **row.document,
            "factor_codings": [
                AnalysisPlanFactorCoding(factor_id=item.factor_id, coding=item.coding)
                for item in row.factor_codings
            ],
            "equivalence_targets": [
                AnalysisPlanEquivalenceTarget.model_validate(item, from_attributes=True)
                for item in row.equivalence_targets
            ],
        }
    )


def _stage_revision(
    db: Session,
    row: ExperimentAnalysisPlanRevision,
    document: AnalysisPlanV1,
    targets: list[ExperimentAnalysisPlanEquivalenceTarget] | None = None,
    effects_pins: tuple[ExperimentAnalysisPlanEffectsPin, ...] = (),
) -> None:
    codings = [
        ExperimentAnalysisPlanFactorCoding(
            plan_revision_id=row.id,
            experiment_id=row.experiment_id,
            workspace_id=row.workspace_id,
            factor_id=item.factor_id,
            coding=item.coding,
        )
        for item in document.factor_codings
    ]
    if codings or targets or effects_pins:
        # Inserting the parent seals its child rows against further writes.
        db.add_all([*codings, *(targets or []), *effects_pins])
        db.flush()
    db.add(row)


def _number_levels(
    db: Session, experiment: Experiment, ids: set[UUID]
) -> tuple[dict[UUID, set[Decimal]], set[UUID]]:
    levels: dict[UUID, set[Decimal]] = {factor_id: set() for factor_id in ids}
    invalid = set()
    query = planned_conditions(experiment.workspace_id, experiment.id)
    for item, unit in db.execute(query.where(ConditionAssignment.factor_id.in_(ids))):
        try:
            value = Decimal(
                item.value_numeric
                if item.value_numeric is not None
                else item.value_categorical or ""
            )
        except InvalidOperation:
            invalid.add(item.factor_id)
            continue
        if not value.is_finite():
            invalid.add(item.factor_id)
        elif unit.design_role != DesignRole.CENTER_POINT:
            levels[item.factor_id].add(value)
    return levels, invalid


def _validate_factor_codings(db: Session, experiment: Experiment, document: AnalysisPlanV1) -> None:
    codings = document.factor_codings
    if not codings:
        return
    ids = {item.factor_id for item in codings}
    factors = {
        row.id: row
        for row in db.scalars(
            select(FactorDefinition).where(
                FactorDefinition.id.in_(ids),
                FactorDefinition.workspace_id == experiment.workspace_id,
                FactorDefinition.experiment_id == experiment.id,
            )
        )
    }
    if ids - factors.keys():
        raise NotVisible()
    if len(ids) != len(codings):
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_duplicate_factor_coding",
            message="Set each factor's coding once.",
        )
    numbers = [factors[item.factor_id] for item in codings if item.coding == "number"]
    if not numbers:
        return
    levels, invalid = _number_levels(db, experiment, {factor.id for factor in numbers})
    for factor in numbers:
        if factor.kind != FactorKind.NUMERIC:
            reason = "the factor must be declared numeric"
        elif factor.id in invalid:
            reason = "all planned levels must be finite decimals"
        elif len(levels[factor.id]) < 2:
            reason = "the design needs at least two distinct non-centre levels"
        else:
            continue
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_number_coding_invalid",
            factor_id=str(factor.id),
            message=f"{factor.name}: {reason}.",
        )


def ensure_analysis_plan(
    db: Session,
    experiment: Experiment,
    operation: str,
    *,
    change_id: UUID,
    document: AnalysisPlanV1 = _EMPTY_ANALYSIS_PLAN,
    convention: AnalysisConventionVersion | None = None,
) -> ExperimentAnalysisPlanRevision:
    """Pin conventions on first use while the caller holds the experiment lock."""
    current = current_analysis_plan(db, experiment)
    if current is not None:
        return current
    convention = convention or current_analysis_convention(db)
    values = document.model_dump(mode="json")
    row = ExperimentAnalysisPlanRevision(
        id=uuid4(),
        workspace_id=experiment.workspace_id,
        experiment_id=experiment.id,
        revision=1,
        document=document.model_dump(mode="json", exclude=_CHILD_FIELDS),
        document_digest=canonical_digest(values, ARTIFACT_V1),
        convention_version_id=convention.id,
        cause="first_use",
        first_use_operation=operation,
        after_results=False,
        results_evidence={},
        correction=False,
        change_id=change_id,
    )
    _stage_revision(db, row, document)
    return row


def _results_evidence(db: Session, experiment: Experiment) -> dict[str, JsonValue]:
    result = ExperimentResponseResult
    rows = db.execute(
        select(result.response_id, func.min(result.published_at), func.count())
        .where(
            result.workspace_id == experiment.workspace_id, result.experiment_id == experiment.id
        )
        .group_by(result.response_id)
    )
    return {
        str(response_id): AnalysisPlanResultEvidence(
            first_result_at=first_result_at, result_count=result_count
        ).model_dump(mode="json")
        for response_id, first_result_at, result_count in rows
    }


def revise_analysis_plan(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    capture_effects: Callable[[Experiment, set[UUID]], dict[UUID, UUID]],
) -> CommandResult:
    """Save a changed analysis plan and record the results available when it was authored."""
    experiment = visible_experiment(db, context.workspace_id, experiment_id, lock=True)
    assert_delegated_draft(experiment, context.actor)
    assert_experiment_editable(experiment, context.request.precondition)

    body = AnalysisPlanRevise.model_validate(context.request.body)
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

    _validate_factor_codings(db, experiment, body.document)
    responses = validate_equivalence_targets(
        db, experiment.workspace_id, experiment.id, body.document
    )
    digest = canonical_digest(body.document.model_dump(mode="json"), ARTIFACT_V1)
    pinned_id = current.convention_version_id if current else latest_convention.id
    new_convention_id = latest_convention.id if body.convention_version is not None else pinned_id
    before_digest = (
        current.document_digest
        if current
        else canonical_digest(_EMPTY_ANALYSIS_PLAN.model_dump(mode="json"), ARTIFACT_V1)
    )
    if digest == before_digest and new_convention_id == pinned_id:
        return experiment_command_result(experiment)

    change_id = uuid4()
    if current is None:
        current = ensure_analysis_plan(
            db,
            experiment,
            context.request.operation,
            change_id=change_id,
            convention=latest_convention,
        )
    pinned_version = db.scalars(
        select(AnalysisConventionVersion.version).where(AnalysisConventionVersion.id == pinned_id)
    ).one()
    new_version = (
        latest_convention.version if body.convention_version is not None else pinned_version
    )
    evidence = _results_evidence(db, experiment)
    before = analysis_plan_document(current)
    previous_targets = {
        AnalysisPlanEquivalenceTarget.model_validate(item, from_attributes=True): item.after_results
        for item in current.equivalence_targets
    }
    target_values = body.document.equivalence_targets
    document = body.document.model_dump(mode="json", exclude=_CHILD_FIELDS)
    changed_responses = {
        item.response_id for item in set(before.equivalence_targets) ^ set(target_values)
    }
    if new_version == pinned_version and before.model_dump(
        mode="json", exclude={"equivalence_targets"}
    ) == body.document.model_dump(mode="json", exclude={"equivalence_targets"}):
        evidence = {key: value for key, value in evidence.items() if UUID(key) in changed_responses}
    affected = {UUID(key) for key in evidence}
    if (
        before.effects_model == body.document.effects_model
        and before.factor_codings == body.document.factor_codings
        and new_version == pinned_version
    ):
        affected &= changed_responses
    captures = capture_effects(experiment, affected) if affected else {}
    revised = ExperimentAnalysisPlanRevision(
        id=uuid4(),
        workspace_id=experiment.workspace_id,
        experiment_id=experiment.id,
        revision=current.revision + 1,
        document=document,
        document_digest=digest,
        convention_version_id=new_convention_id,
        cause="revision",
        after_results=bool(evidence),
        results_evidence=evidence,
        correction=body.correction,
        correction_evidence=body.correction_evidence if body.correction else None,
        reason=body.reason,
        change_id=change_id,
    )
    _stage_revision(
        db,
        revised,
        body.document,
        [
            ExperimentAnalysisPlanEquivalenceTarget(
                **item.model_dump(),
                plan_revision_id=revised.id,
                workspace_id=experiment.workspace_id,
                experiment_id=experiment.id,
                analysis_scale=responses[item.response_id].scale,
                after_results=previous_targets.get(item, str(item.response_id) in evidence),
            )
            for item in target_values
        ],
        tuple(
            ExperimentAnalysisPlanEffectsPin(
                plan_revision_id=revised.id,
                experiment_id=experiment.id,
                workspace_id=experiment.workspace_id,
                response_id=response_id,
                capture_id=capture_id,
            )
            for response_id, capture_id in captures.items()
        ),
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
                "document": document,
                "convention_version": new_version,
            }
        },
        change_id=change_id,
        reason=body.reason,
    )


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
    return ["primary_question"] if db.scalar(select(control.exists() & optimizing.exists())) else []


def _revision_read(
    row: ExperimentAnalysisPlanRevision,
    version: int,
    previous: ExperimentAnalysisPlanRevision | None,
    before_version: int | None,
    change: ExperimentChange | None,
) -> AnalysisPlanRevisionRead:
    document = analysis_plan_document(row)
    after = document.model_dump(mode="json")
    before = analysis_plan_document(previous).model_dump(mode="json") if previous else {}
    fields = [
        AnalysisPlanFieldChange(
            path=f"/document/{key}", before=before.get(key), after=after.get(key)
        )
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    ]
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
        actor=change.actor_name if change else "system",
        actor_principal_id=change.actor_principal_id if change else None,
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
    factors, responses = equivalence_options(db, workspace_id, experiment_id)
    return AnalysisPlanRead(
        current=current,
        current_convention_version=current_analysis_convention(db).version,
        missing_declarations=_missing_declarations(db, workspace_id, experiment_id, current),
        effects_model_suggestion=effects_model_suggestion,
        effects_factor_coding_suggestions=effects_factor_coding_suggestions,
        equivalence_factors=factors,
        equivalence_responses=responses,
        revisions=revisions,
        total=total,
        limit=limit,
        offset=offset,
    )
