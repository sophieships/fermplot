"""Prediction at a setting named for one Effects response."""

from typing import Literal
from uuid import UUID

from pydantic import MISSING, ConfigDict

from app.schemas.analysis_plans import EffectsModel
from app.schemas.common import (
    ClosedStrict,
    DecimalRead,
    Digest,
    FiniteFloat,
    ResponseModel,
    allow_omitted_response_fields,
)
from app.schemas.experiment_design import TreatmentFactorValue
from app.schemas.retained_balance_results import BalanceBasis, BalanceUnit
from app.schemas.retained_inputs import RetainedUnit
from app.schemas.scientific_specs import MethodName
from app.schemas.study_effects import EffectsRefusalReason, WithheldReason
from app.schemas.study_effects_candidates import Bounds, EffectsBlockSpread, EffectsPointPrediction

PredictionUnavailable = (
    EffectsRefusalReason
    | WithheldReason
    | Literal["exploratory_screening", "split_plot_prediction"]
)
ConfirmationUnavailable = Literal[
    "execution_block_required",
    "factor_units_differ",
    "unsupported_precision",
    "undeclared_level",
    "no_measurable_residual_variation",
]


class EffectsNamedPrediction(EffectsPointPrediction):
    """The requested coordinates and prediction at the selected block or block average."""

    prediction: Bounds | None
    one_sided: Bounds | None
    runs: Literal[1] | None
    coded: dict[str, str | FiniteFloat]
    natural: dict[str, str | DecimalRead]
    block: str | None


class EffectsPredictionLimit(ClosedStrict):
    """The response's plan limit and the bounds used for its verdict."""

    lower: FiniteFloat | None
    upper: FiniteFloat | None
    verdict: Literal["pass", "fail", "unknown"]
    bounds: Bounds | None


class ConfirmationReview(ClosedStrict):
    """The design, response and fitted model behind one executable prediction."""

    review_digest: Digest
    factor_values: list[TreatmentFactorValue]
    response_label: str
    spec_version_id: UUID
    spec_version: int
    spec_digest: Digest
    method: MethodName
    output_unit: RetainedUnit | None
    output_dimensionless: bool
    balance_unit: BalanceUnit | BalanceBasis | None
    scale: Literal["raw", "log"]
    analysis_plan_revision: int
    convention_version: int
    confidence_level: FiniteFloat
    model: EffectsModel
    model_version: int
    model_factor_ids: list[UUID]
    interaction_factor_ids: list[UUID]


class EffectsPredictionRead(ClosedStrict, ResponseModel):
    """The named prediction or the Effects reason it is unavailable."""

    model_config = ConfigDict(
        json_schema_extra=allow_omitted_response_fields("confirmation_reason")
    )

    response_id: UUID
    inputs_digest: Digest | None
    reason: PredictionUnavailable | None
    prediction: EffectsNamedPrediction | None
    limit: EffectsPredictionLimit | None
    blocks_differ: EffectsBlockSpread | None
    confirmation: ConfirmationReview | None = None
    confirmation_reason: ConfirmationUnavailable | MISSING = MISSING
