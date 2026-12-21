"""Prediction at a setting named for one Effects response."""

from typing import Literal
from uuid import UUID

from app.schemas.common import ClosedStrict, DecimalRead, Digest, FiniteFloat
from app.schemas.study_effects import EffectsRefusalReason, WithheldReason
from app.schemas.study_effects_candidates import Bounds, EffectsBlockSpread, EffectsPointPrediction

PredictionUnavailable = (
    EffectsRefusalReason
    | WithheldReason
    | Literal["exploratory_screening", "split_plot_prediction"]
)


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


class EffectsPredictionRead(ClosedStrict):
    """The named prediction or the Effects reason it is unavailable."""

    response_id: UUID
    inputs_digest: Digest | None
    reason: PredictionUnavailable | None
    prediction: EffectsNamedPrediction | None
    limit: EffectsPredictionLimit | None
    blocks_differ: EffectsBlockSpread | None
