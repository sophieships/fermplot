"""Load a study's Effects inputs and fit or predict from those values."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from operator import attrgetter
from typing import Self
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by, array
from sqlalchemy.orm import Session, aliased

from app.core.choice_records import person_origin
from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorCoding
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.analysis_plans import (
    ExperimentAnalysisPlanFactorCoding,
    ExperimentAnalysisPlanInteraction,
    ExperimentAnalysisPlanRevision,
)
from app.models.domain import (
    ExperimentChange,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
)
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget, AnalysisPlanV1
from app.schemas.prepared_study import PreparedSelection, PreparedStudy, PreparedUnit
from app.schemas.study_effects import StudyEffectsRead
from app.schemas.study_effects_prediction import EffectsPredictionRead
from app.services.analysis_plan_controls import control_preview
from app.services.analysis_plan_documents import analysis_plan_document
from app.services.analysis_plan_equivalence import planned_study_units
from app.services.analysis_plans import current_analysis_plan
from app.services.effects.fit import EffectsPredictor, Scale, StudyUnit, named_prediction
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.provenance import EffectsPlan, EffectsScale
from app.services.effects.retained.queries import active_factors, planned_unit_symbols
from app.services.effects.retained.read import EffectsPurpose, study_effects
from app.services.experiments import visible_experiment
from app.services.prepared_study import prepare_study


def _required_responses(
    requested: list[UUID], optimizers: set[UUID], plan: EffectsPlan | None
) -> list[UUID]:
    if plan is not None and optimizers.intersection(requested):
        return list(dict.fromkeys([*requested, *plan.response_limits]))
    return requested


@dataclass(frozen=True, slots=True)
class EffectsInputs:
    """The prepared study and the choices and design inputs for its fit."""

    study: PreparedStudy
    factors: tuple[ActiveFactor, ...]
    scales: Mapping[UUID, EffectsScale]
    plan: EffectsPlan | None
    planned_units: tuple[StudyUnit, ...]
    unexecuted_units: tuple[PreparedUnit, ...]
    unit_symbols: Mapping[UUID, str]
    control_levels: Mapping[UUID, str]
    response_ids: tuple[UUID, ...] | None

    def for_response(self, identity: UUID) -> Self:
        """Select one response and the limit dependencies needed for its fit."""
        by_id = {item.id: item for item in self.study.responses}
        optimizers = {
            item.id
            for item in self.study.responses
            if item.objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE)
        }
        ids = _required_responses([identity], optimizers, self.plan)
        responses = [by_id[key] for key in ids]
        return replace(
            self,
            study=self.study.model_copy(update={"responses": responses}),
            response_ids=(identity,),
        )

    def digest(self) -> str:
        """Hash all loaded inputs, including the presentation and choice provenance."""
        return canonical_digest(_EFFECTS_INPUTS.dump_python(self, mode="json"), ARTIFACT_V1)


_EFFECTS_INPUTS = TypeAdapter(EffectsInputs)


@dataclass(frozen=True, slots=True)
class FittedEffects:
    """The read payload, available predictors and runs consumed by the requested fits."""

    effects: StudyEffectsRead
    predictors: Mapping[UUID, EffectsPredictor]
    consumed_runs: frozenset[UUID]


def _model_origin(
    db: Session, revision: ExperimentAnalysisPlanRevision, document: AnalysisPlanV1
) -> PersonOrigin | None:
    selected, pair = document.model_factor_ids, document.interaction_factor_ids
    if not (document.effects_model or selected or pair):
        return None
    row = ExperimentAnalysisPlanRevision
    coding = ExperimentAnalysisPlanFactorCoding
    interaction = ExperimentAnalysisPlanInteraction
    scope = (row.workspace_id == revision.workspace_id, row.experiment_id == revision.experiment_id)
    factors = (
        select(func.array_agg(aggregate_order_by(coding.factor_id, coding.factor_id)))
        .where(coding.plan_revision_id == row.id, coding.model_factor)
        .correlate(row)
    )
    selected_pair = (
        select(array([interaction.first_factor_id, interaction.second_factor_id]))
        .where(interaction.plan_revision_id == row.id)
        .correlate(row)
    )
    previous = (
        select(func.max(row.revision))
        .where(
            *scope,
            row.revision < revision.revision,
            or_(
                row.document["effects_model"].astext.is_distinct_from(document.effects_model),
                factors.scalar_subquery().is_distinct_from(selected or None),
                selected_pair.scalar_subquery().is_distinct_from(pair or None),
            ),
        )
        .scalar_subquery()
    )
    change, authored_revision = db.execute(
        select(ExperimentChange, row.revision)
        .select_from(ExperimentChange)
        .join(row, row.change_id == ExperimentChange.id)
        .where(*scope, row.revision > func.coalesce(previous, 0), row.revision <= revision.revision)
        .order_by(row.revision)
        .limit(1)
    ).one()
    assert change.actor_principal_id is not None
    origin = person_origin(
        change.actor_name, change.actor_principal_id, change.created_at, "experiment"
    )
    if selected or pair:
        return origin.model_copy(update={"analysis_plan_revision": authored_revision})
    return origin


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
        .where(coding.plan_revision_id == revision.id, coding.coding.is_not(None))
    )
    choices = {}
    for factor_id, value, authored_revision, author in rows:
        assert author.actor_principal_id is not None and value is not None
        origin = person_origin(
            author.actor_name, author.actor_principal_id, author.created_at, "experiment"
        )
        choices[factor_id] = (
            value,
            origin.model_copy(update={"analysis_plan_revision": authored_revision}),
        )
    return choices


def load_effects_inputs(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    *,
    prepared: PreparedStudy | None = None,
    editable: bool | None = None,
) -> EffectsInputs:
    """Load the inputs needed to fit the selected responses."""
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
            _model_origin(db, revision, document),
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
            constrain_candidates=document.constrain_candidates,
            factor_strata={item.factor_id: item.stratum for item in document.factor_strata},
            model_factor_ids=tuple(document.model_factor_ids),
            interaction_factor_ids=tuple(document.interaction_factor_ids),
        )
    requested = selection.response_ids
    ids = _required_responses(requested or list(scales), optimizers, plan)
    study = (
        prepared
        if prepared is not None
        else prepare_study(
            db,
            workspace_id,
            experiment_id,
            selection.model_copy(update={"response_ids": ids or None}),
            editable=editable,
        )
    )
    factors = tuple(active_factors(db, workspace_id, experiment_id))
    planned, unexecuted = planned_study_units(
        db, workspace_id, experiment_id, {factor.id: factor.name for factor in factors}
    )
    return EffectsInputs(
        study=study,
        factors=factors,
        scales=scales,
        plan=plan,
        planned_units=tuple(sorted(planned, key=attrgetter("unit_id"))),
        unexecuted_units=tuple(sorted(unexecuted, key=attrgetter("id"))),
        unit_symbols=planned_unit_symbols(db, study.rows, unexecuted),
        control_levels={
            item.factor_id: item.value
            for item in control_preview(db, workspace_id, experiment_id, {}).before.factors
            if item.value is not None
        },
        response_ids=tuple(requested) if requested is not None else None,
    )


def fit_effects(inputs: EffectsInputs, *, purpose: EffectsPurpose = "display") -> FittedEffects:
    """Fit a loaded study without a database session."""
    effects, predictors, consumed_runs = study_effects(
        inputs.study,
        inputs.factors,
        inputs.scales,
        inputs.plan,
        planned_units=inputs.planned_units,
        unexecuted_units=inputs.unexecuted_units,
        unit_symbols=inputs.unit_symbols,
        control_levels=inputs.control_levels,
        response_ids=inputs.response_ids,
        purpose=purpose,
    )
    return FittedEffects(effects, predictors, consumed_runs)


def predict_effects(
    inputs: EffectsInputs,
    response_id: UUID,
    setting: Sequence[str],
    block: str | None,
) -> EffectsPredictionRead:
    """Predict at a named setting using the response's fit and pinned limit."""
    fitted = fit_effects(inputs, purpose="prediction")
    response = {item.response_id: item for item in fitted.effects.responses}[response_id]
    return named_prediction(
        response,
        fitted.predictors.get(response_id),
        inputs.plan.response_limits.get(response_id) if inputs.plan is not None else None,
        fitted.effects.factor_ids,
        setting,
        block,
    )
