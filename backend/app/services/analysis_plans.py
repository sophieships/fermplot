"""First-use convention pins and authored analysis plan revisions."""

from typing import Literal
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.response_objective import ResponseObjective
from app.kernel.refusals import Refusal, RefusalKind
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    SampleRole,
)
from app.schemas.analysis_plans import (
    AnalysisPlanFieldChange,
    AnalysisPlanRead,
    AnalysisPlanResultEvidence,
    AnalysisPlanRevise,
    AnalysisPlanRevisionRead,
    AnalysisPlanV1,
    EffectsModelSuggestion,
)
from app.services.analysis_conventions import current_analysis_convention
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
        workspace_id=experiment.workspace_id,
        experiment_id=experiment.id,
        revision=1,
        document=values,
        document_digest=canonical_digest(values, ARTIFACT_V1),
        convention_version_id=convention.id,
        cause="first_use",
        first_use_operation=operation,
        after_results=False,
        results_evidence={},
        correction=False,
        change_id=change_id,
    )
    db.add(row)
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
    db: Session, context: CommandContext, experiment_id: UUID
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

    document = body.document.model_dump(mode="json")
    digest = canonical_digest(document, ARTIFACT_V1)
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
    db.add(
        ExperimentAnalysisPlanRevision(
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
    )
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"analysis_plan": {"document": current.document, "convention_version": pinned_version}},
        {"analysis_plan": {"document": document, "convention_version": new_version}},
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
    before: dict[str, JsonValue] | None,
    before_version: int | None,
    change: ExperimentChange | None,
) -> AnalysisPlanRevisionRead:
    before = before or {}
    fields = [
        AnalysisPlanFieldChange(
            path=f"/document/{key}", before=before.get(key), after=row.document.get(key)
        )
        for key in sorted(before.keys() | row.document.keys())
        if before.get(key) != row.document.get(key)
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
        document=AnalysisPlanV1.model_validate(row.document),
        document_digest=row.document_digest,
        convention_version=version,
        cause=row.cause,
        first_use_operation=row.first_use_operation,
        after_results=row.after_results,
        results_evidence={
            UUID(key): AnalysisPlanResultEvidence.model_validate(value)
            for key, value in row.results_evidence.items()
        },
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
            previous.document,
            previous_convention.version,
            ExperimentChange,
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
        revisions=revisions,
        total=total,
        limit=limit,
        offset=offset,
    )
