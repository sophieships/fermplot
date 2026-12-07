"""Load the design, scales, and pinned plan for an Effects read."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.core.choice_records import person_origin
from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorCoding, study_level_label
from app.core.study_limits import PLANNING_LIMITS
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import (
    ExperimentAnalysisPlanFactorCoding,
    ExperimentAnalysisPlanRevision,
)
from app.models.domain import (
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    FactorDefinition,
    FactorDefinitionVersion,
    Run,
    SampleRole,
    Unit,
)
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import (
    AnalysisPlanEquivalenceTarget,
    AnalysisPlanV1,
    EffectsFactorCodingSuggestion,
    EffectsModel,
    EffectsModelSuggestion,
)
from app.schemas.prepared_study import PreparedRun, PreparedSelection, PreparedStudy
from app.schemas.study_effects import StudyEffectsRead
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.analysis_plan_equivalence import planned_study_units
from app.services.analysis_plans import analysis_plan_document, current_analysis_plan
from app.services.cohort import resolve_cohort
from app.services.experiments import visible_experiment
from app.services.prepared_study import prepare_design_runs, prepare_study, read_unit_conditions
from app.services.study_effects import Scale
from app.services.study_effects_prediction_read import named_prediction
from app.services.study_effects_predictions import EffectsPredictor
from app.services.study_effects_prepared_design import ActiveFactor, effects_suggestions
from app.services.study_effects_read import (
    EffectsPlan,
    EffectsScale,
    study_effects,
)


def _active_factors(db: Session, workspace_id: UUID, experiment_id: UUID) -> list[ActiveFactor]:
    latest = (
        select(func.max(FactorDefinitionVersion.version))
        .where(FactorDefinitionVersion.factor_id == FactorDefinition.id)
        .correlate(FactorDefinition)
        .scalar_subquery()
    )
    rows = db.execute(
        select(FactorDefinition.id, FactorDefinition.name, latest, FactorDefinition.kind)
        .where(
            FactorDefinition.workspace_id == workspace_id,
            FactorDefinition.experiment_id == experiment_id,
            FactorDefinition.retired_at.is_(None),
        )
        .order_by(FactorDefinition.position, FactorDefinition.id)
    ).all()
    return [ActiveFactor(identity, name, version, kind) for identity, name, version, kind in rows]


def _planned_unit_symbols(db: Session, runs: Sequence[PreparedRun]) -> dict[UUID, str]:
    ids = {
        item.unit_id
        for run in runs
        if run.unit is not None
        for item in run.unit.conditions
        if item.kind == "planned" and item.unit_id is not None
    }
    if not ids:
        return {}
    return {
        identity: symbol
        for identity, symbol in db.execute(
            select(Unit.id, Unit.symbol).where(Unit.id.in_(ids))
        ).tuples()
    }


def _control_levels(db: Session, workspace_id: UUID, experiment_id: UUID) -> dict[UUID, str]:
    unit = ExperimentDesignUnit
    controls = db.scalars(
        select(unit.id).where(
            unit.workspace_id == workspace_id,
            unit.experiment_id == experiment_id,
            unit.retired_at.is_(None),
            unit.sample_role == SampleRole.CONTROL,
        )
    ).all()
    levels: dict[UUID, list[str]] = {}
    for conditions in read_unit_conditions(db, workspace_id, controls).values():
        for condition in conditions:
            if condition.kind != "planned":
                continue
            value = condition.value_categorical
            if condition.value_numeric is not None:
                value = study_level_label(condition.value_numeric)
            assert value is not None
            levels.setdefault(condition.factor_id, []).append(value)
    return {
        factor: values[0]
        for factor, values in levels.items()
        if len(values) == len(controls) and len(set(values)) == 1
    }


def read_effects_suggestions(
    db: Session, workspace_id: UUID, experiment_id: UUID
) -> tuple[EffectsModelSuggestion | None, list[EffectsFactorCodingSuggestion]]:
    """Suggest Effects terms and codings without reading response cells or results."""
    factors = _active_factors(db, workspace_id, experiment_id)
    if not factors:
        return None, []
    query, _ = resolve_cohort(db, workspace_id, experiment_id, PreparedSelection())
    limit = PLANNING_LIMITS["home_runs"]
    rows = db.execute(query.order_by(Run.id).limit(limit + 1)).mappings().all()
    model, numeric = None, None
    if len(rows) <= limit:
        revision = current_analysis_plan(db, visible_experiment(db, workspace_id, experiment_id))
        requested = (
            AnalysisPlanV1.model_validate(revision.document).effects_model if revision else None
        )
        codings = (
            {item.factor_id: item.coding for item in revision.factor_codings} if revision else {}
        )
        runs = prepare_design_runs(db, workspace_id, rows)
        model, numeric = effects_suggestions(
            runs,
            factors,
            _planned_unit_symbols(db, runs),
            requested,
            codings,
            planned_units=planned_study_units(
                db, workspace_id, experiment_id, {factor.id: factor.name for factor in factors}
            ),
        )
    return model, [
        EffectsFactorCodingSuggestion(
            factor_id=factor.id,
            name=factor.name,
            coding=None
            if numeric is None
            else "number"
            if factor.name in numeric
            else "categories",
        )
        for factor in factors
        if factor.kind == "numeric"
    ]


def _model_origin(
    db: Session, revision: ExperimentAnalysisPlanRevision, model: EffectsModel
) -> PersonOrigin:
    row = ExperimentAnalysisPlanRevision
    scope = (row.workspace_id == revision.workspace_id, row.experiment_id == revision.experiment_id)
    previous = (
        select(func.max(row.revision))
        .where(
            *scope,
            row.revision < revision.revision,
            row.document["effects_model"].astext.is_distinct_from(model),
        )
        .scalar_subquery()
    )
    change = db.scalars(
        select(ExperimentChange)
        .join(row, row.change_id == ExperimentChange.id)
        .where(*scope, row.revision > func.coalesce(previous, 0), row.revision <= revision.revision)
        .order_by(row.revision)
        .limit(1)
    ).one()
    assert change.actor_principal_id is not None
    return person_origin(
        change.actor_name, change.actor_principal_id, change.created_at, "experiment"
    )


def _factor_coding_origins(
    db: Session, revision: ExperimentAnalysisPlanRevision
) -> dict[UUID, tuple[FactorCoding, PersonOrigin]]:
    row = ExperimentAnalysisPlanRevision
    coding = ExperimentAnalysisPlanFactorCoding
    earlier = aliased(row)
    earlier_coding = aliased(coding)
    change = ExperimentChange
    previous = (
        select(func.max(earlier.revision))
        .outerjoin(
            earlier_coding,
            (earlier_coding.plan_revision_id == earlier.id)
            & (earlier_coding.factor_id == coding.factor_id),
        )
        .where(
            earlier.workspace_id == revision.workspace_id,
            earlier.experiment_id == revision.experiment_id,
            earlier.revision < revision.revision,
            earlier_coding.coding.is_distinct_from(coding.coding),
        )
        .correlate(coding)
        .scalar_subquery()
    )
    rows = db.execute(
        select(coding.factor_id, coding.coding, row.revision, change)
        .select_from(coding)
        .join(
            row,
            (row.experiment_id == coding.experiment_id)
            & (row.workspace_id == coding.workspace_id)
            & (row.revision == func.coalesce(previous, 0) + 1),
        )
        .join(change, change.id == row.change_id)
        .where(coding.plan_revision_id == revision.id)
    )
    choices = {}
    for factor_id, value, authored_revision, author in rows:
        assert author.actor_principal_id is not None
        origin = person_origin(
            author.actor_name, author.actor_principal_id, author.created_at, "experiment"
        )
        choices[factor_id] = (
            value,
            origin.model_copy(update={"analysis_plan_revision": authored_revision}),
        )
    return choices


def read_study_effects(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    *,
    prepared: PreparedStudy | None = None,
    consumed_runs: set[UUID] | None = None,
) -> tuple[StudyEffectsRead, PreparedStudy]:
    """Fit the selected responses and return the prepared inputs used for the read."""
    read = _read_effects(db, workspace_id, experiment_id, selection, prepared, consumed_runs)
    return read.effects, read.study


def read_study_prediction(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    response_id: UUID,
    setting: Sequence[str],
    block: str | None,
) -> EffectsPredictionRead:
    """Predict with the selected response's Effects fit and its final inputs digest."""
    read = _read_effects(
        db, workspace_id, experiment_id, PreparedSelection(response_ids=[response_id])
    )
    (response,) = read.effects.responses
    return named_prediction(
        response,
        read.predictors.get(response_id),
        read.plan.response_limits.get(response_id) if read.plan is not None else None,
        read.effects.factor_ids,
        setting,
        block,
    )


@dataclass(frozen=True, slots=True)
class _EffectsRead:
    effects: StudyEffectsRead
    study: PreparedStudy
    predictors: dict[UUID, EffectsPredictor]
    plan: EffectsPlan | None


def _read_effects(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    prepared: PreparedStudy | None = None,
    consumed_runs: set[UUID] | None = None,
) -> _EffectsRead:
    response = ExperimentResponseDefinition
    first_spec = ExperimentResponseSpecVersion
    change = ExperimentChange
    active = db.execute(
        select(
            response.id,
            response.analysis_scale,
            response.objective,
            change.actor_name,
            change.actor_principal_id,
            change.created_at,
        )
        .select_from(response)
        .outerjoin(
            first_spec,
            (first_spec.response_id == response.id)
            & (first_spec.version == 1)
            & (response.analysis_scale == Scale.LOG.value),
        )
        .outerjoin(change, change.id == first_spec.change_id)
        .where(
            response.workspace_id == workspace_id,
            response.experiment_id == experiment_id,
            response.retired_at.is_(None),
        )
        .order_by(response.position, response.id)
    ).all()
    scales = {}
    optimizers = set()
    for identity, scale, objective, actor, principal_id, time in active:
        if objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE):
            optimizers.add(identity)
        origin = None
        if scale == Scale.LOG:
            assert actor is not None and principal_id is not None and time is not None, (
                "a log-scale response has an authored first spec version"
            )
            origin = person_origin(actor, principal_id, time, "response")
        scales[identity] = EffectsScale(Scale(scale), origin)
    experiment = visible_experiment(db, workspace_id, experiment_id)
    revision = current_analysis_plan(db, experiment)
    plan = None
    if revision is not None:
        pinned = db.execute(
            select(AnalysisConventionVersion).where(
                AnalysisConventionVersion.id == revision.convention_version_id
            )
        ).scalar_one()
        document = analysis_plan_document(revision)
        model = document.effects_model
        plan = EffectsPlan(
            revision.revision,
            pinned.version,
            AnalysisConventionsV1.model_validate(pinned.document),
            model,
            _model_origin(db, revision, model) if model is not None else None,
            _factor_coding_origins(db, revision),
            tuple(
                sorted(
                    (
                        (
                            AnalysisPlanEquivalenceTarget.model_validate(
                                item, from_attributes=True
                            ),
                            item.after_results,
                        )
                        for item in revision.equivalence_targets
                    ),
                    key=lambda entry: entry[0].key,
                )
            ),
            primary_question=document.primary_question,
            response_limits={
                item.response_id: item
                for item in document.response_limits
                if item.response_id in scales
            },
        )
    requested = selection.response_ids
    ids = requested or list(scales)
    if plan is not None and optimizers.intersection(ids):
        ids = list(dict.fromkeys([*ids, *plan.response_limits]))
    study = (
        prepared
        if prepared is not None
        else prepare_study(
            db,
            workspace_id,
            experiment_id,
            selection.model_copy(update={"response_ids": ids or None}),
        )
    )
    factors = _active_factors(db, workspace_id, experiment_id)
    predictors: dict[UUID, EffectsPredictor] = {}
    effects = study_effects(
        study,
        factors,
        scales,
        plan,
        planned_units=planned_study_units(
            db, workspace_id, experiment_id, {factor.id: factor.name for factor in factors}
        ),
        unit_symbols=_planned_unit_symbols(db, study.rows),
        consumed_runs=consumed_runs,
        control_levels=_control_levels(db, workspace_id, experiment_id),
        response_ids=requested,
        predictors=predictors,
    )
    return _EffectsRead(effects, study, predictors, plan)
