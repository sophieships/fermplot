"""Commit the reviewed one-unit prediction and its planned values in one design edit."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from pydantic import MISSING
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_limits import PLANNING_LIMITS
from app.db.database import scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import ExperimentDesignUnit, ExperimentResponseDefinition, FactorDefinition
from app.models.effects_captures import ExperimentConfirmation
from app.schemas.experiment_confirmations import CommitConfirmation
from app.schemas.experiment_design import TreatmentFactorValue, stored_decimal
from app.schemas.prepared_study import PreparedSelection
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_prediction import (
    ConfirmationReview,
    ConfirmationUnavailable,
    EffectsNamedPrediction,
    EffectsPredictionRead,
)
from app.services.analysis_plans import current_analysis_plan
from app.services.command_receipts import CommandContext, CommandResult
from app.services.command_transactions import InputsChanged
from app.services.effects.fit import named_prediction, setting_values
from app.services.effects.retained.captures import lock_effects_inputs
from app.services.effects.retained.inputs import EffectsInputs, fit_effects, load_effects_inputs
from app.services.experiment_conditions import stage_conditions
from app.services.experiment_design import UNIT_FIELDS, _capacity, _locked_experiment, _visible_rows
from app.services.experiments import (
    assert_experiment_editable,
    publish_experiment_change,
    visible_experiment,
)
from app.services.prepared_matrix_values import response_cell
from app.services.scientific_catalog import fence_catalog_epoch


def _planned_values(
    inputs: EffectsInputs, fit: EffectsFit, point: EffectsNamedPrediction
) -> list[TreatmentFactorValue] | ConfirmationUnavailable:
    # The fit rejects mixed units. Compare one contributing row with today's definitions
    # by unit ID, since a new factor version may have changed units since planning.
    run_id = fit.units[0].run_ids[0]
    source = next(run.unit for run in inputs.study.rows if run.id == run_id)
    assert source is not None
    planned = {item.factor_id: item for item in source.conditions if item.kind == "planned"}
    values = []
    for factor in inputs.factors:
        assert factor.version_id is not None
        if planned[factor.id].unit_id != factor.unit_id:
            return "factor_units_differ"
        value = str(point.natural[factor.name])
        numeric = factor.kind == "numeric"
        if numeric:
            try:
                value = stored_decimal(value, "Numeric values")
            except ValueError:
                return "unsupported_precision"
        elif value not in factor.levels:
            return "undeclared_level"
        values.append(
            TreatmentFactorValue(
                factor_id=factor.id,
                factor_version_id=factor.version_id,
                factor_name=factor.name,
                value_numeric=value if numeric else None,
                value_categorical=None if numeric else value,
                unit_id=factor.unit_id,
                unit_symbol=inputs.unit_symbols.get(factor.unit_id) if factor.unit_id else None,
                dimensionless=numeric and factor.unit_id is None,
            )
        )
    return values


def predict_effects(
    inputs: EffectsInputs,
    response_id: UUID,
    setting: Sequence[str],
    block: str | None,
) -> EffectsPredictionRead:
    """Offer a commitment only for an executable, exactly storable named prediction."""
    fitted = fit_effects(inputs, purpose="prediction")
    response = next(item for item in fitted.effects.responses if item.response_id == response_id)
    predictor = fitted.predictors.get(response_id)
    plan = inputs.plan
    read = named_prediction(
        response,
        predictor,
        plan.response_limits.get(response_id) if plan else None,
        fitted.effects.factor_ids,
        setting,
        block,
    )
    if predictor is None:
        return read
    if not predictor.has_execution_block(block):
        return read.model_copy(update={"confirmation_reason": "execution_block_required"})
    point, fit = read.prediction, response.fit
    assert point is not None and point.runs == 1
    if point.prediction is None:
        return read.model_copy(update={"confirmation_reason": "no_measurable_residual_variation"})
    assert isinstance(fit, EffectsFit) and plan is not None
    values = _planned_values(inputs, fit, point)
    if isinstance(values, str):
        return read.model_copy(update={"confirmation_reason": values})
    version = next(
        item.spec_version_id for item in inputs.study.responses if item.id == response_id
    )
    spec = next(item for item in inputs.study.specs if item.id == version)
    balance_unit = None
    if spec.spec.schema_version == 2:
        training = {run_id for unit in fit.units for run_id in unit.run_ids}
        scalar = next(
            cell.scalar
            for run in inputs.study.rows
            if run.id in training
            if isinstance((cell := response_cell(run, response_id)).scalar, RetainedBalanceResult)
            and cell.scalar.outcome == "value"
        )
        balance_unit = scalar.basis or scalar.unit
    review = ConfirmationReview(
        review_digest=canonical_digest(
            {"snapshot": inputs.digest(), "prediction": read.model_dump(mode="json")}, ARTIFACT_V1
        ),
        factor_values=values,
        response_label=response.label,
        spec_version_id=spec.id,
        spec_version=spec.version,
        spec_digest=spec.spec_digest,
        method=spec.spec.calculation.method,
        output_unit=response.output_unit,
        output_dimensionless=spec.spec.schema_version == 1 and spec.spec.output.dimensionless,
        balance_unit=balance_unit,
        scale=response.scale,
        analysis_plan_revision=plan.revision,
        convention_version=plan.convention_version,
        confidence_level=plan.convention.confidence_level,
        model=fit.model,
        model_version=fit.model_version,
        model_factor_ids=[fitted.effects.factor_ids[name] for name in fit.factors],
        interaction_factor_ids=list(plan.interaction_factor_ids),
    )
    return read.model_copy(update={"confirmation": review})


@dataclass(frozen=True)
class PreparedConfirmation:
    prediction: EffectsPredictionRead
    snapshot_digest: str


def check_confirmation_visibility(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    body: CommitConfirmation,
) -> None:
    """Scope every requested identity before preparing a fit or replaying a receipt."""
    visible_experiment(db, workspace_id, experiment_id)
    _visible_rows(
        db, ExperimentResponseDefinition, workspace_id, experiment_id, {str(body.response_id)}
    )
    _visible_rows(
        db,
        FactorDefinition,
        workspace_id,
        experiment_id,
        {str(identity) for identity in setting_values(body.setting)},
    )


def prepare_confirmation(
    bind: Engine | Connection,
    workspace_id: UUID,
    experiment_id: UUID,
    body: CommitConfirmation,
    precondition: str | None,
    admit: Callable[[], None],
) -> PreparedConfirmation:
    """Reproduce the reviewed prediction before taking write locks."""
    with scientific_read_session(bind) as snapshot:
        experiment = visible_experiment(snapshot, workspace_id, experiment_id)
        assert_experiment_editable(experiment, precondition)
        admit()
        inputs = load_effects_inputs(
            snapshot,
            workspace_id,
            experiment_id,
            PreparedSelection(response_ids=[body.response_id]),
        )
    prediction = predict_effects(inputs, body.response_id, body.setting, body.block)
    if prediction.confirmation is None:
        reason = prediction.confirmation_reason
        raise Refusal(
            RefusalKind.CONFLICT,
            "confirmation_unavailable",
            reason=prediction.reason if reason is MISSING else reason,
        )
    if prediction.confirmation.review_digest != body.review_digest:
        raise InputsChanged()
    return PreparedConfirmation(prediction, inputs.digest())


def commit_confirmation(
    db: Session,
    context: CommandContext,
    experiment_id: UUID,
    body: CommitConfirmation,
    prepared: PreparedConfirmation,
) -> CommandResult:
    """Check the full load under the same fences as a revision capture before publishing."""
    experiment = _locked_experiment(db, context, experiment_id)
    lock_effects_inputs(db, experiment)
    inputs = load_effects_inputs(
        db, context.workspace_id, experiment_id, PreparedSelection(response_ids=[body.response_id])
    )
    assert inputs.study.catalogue_epoch is not None
    fence_catalog_epoch(db, int(inputs.study.catalogue_epoch))
    if inputs.digest() != prepared.snapshot_digest:
        raise InputsChanged()
    revision = current_analysis_plan(db, experiment)
    review = prepared.prediction.confirmation
    assert revision is not None and review is not None
    _capacity(db, ExperimentDesignUnit, experiment, 1, 0, PLANNING_LIMITS["planned_units"])
    unit = ExperimentDesignUnit(
        id=uuid4(),
        workspace_id=context.workspace_id,
        experiment_id=experiment_id,
        label=body.label,
        position=body.position,
        sample_role="treatment",
        design_role="validation",
        replicate_kind="independent",
        block_label=body.block,
    )
    db.add(unit)
    db.flush()
    change_id = uuid4()
    assignments = [
        {
            "kind": "planned",
            "unit_id": str(unit.id),
            "factor_id": str(value.factor_id),
            "value_numeric": value.value_numeric,
            "value_categorical": value.value_categorical,
        }
        for value in review.factor_values
    ]
    before, after = stage_conditions(
        db, context, experiment, change_id, assignments, lambda _: None
    )
    db.add(
        ExperimentConfirmation(
            unit_id=unit.id,
            workspace_id=context.workspace_id,
            experiment_id=experiment_id,
            response_id=body.response_id,
            spec_version_id=review.spec_version_id,
            plan_revision_id=revision.id,
            change_id=change_id,
            payload=prepared.prediction.model_dump_json(),
        )
    )
    return publish_experiment_change(
        db,
        context,
        experiment,
        {"units": {str(unit.id): None}, "assignments": before},
        {
            "units": {str(unit.id): {field: getattr(unit, field) for field in UNIT_FIELDS}},
            "assignments": after,
            "confirmation": {
                "response_id": str(body.response_id),
                "review_digest": body.review_digest,
            },
        },
        change_id=change_id,
    )
