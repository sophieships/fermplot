"""Surface, prediction support and limit verdicts for Effects fits."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat, PositiveInt

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, DecimalRead

Bounds = tuple[FiniteFloat, FiniteFloat]
SurfaceClass = Literal["maximum", "minimum", "saddle", "ridge"]
RunsPerUnit = Annotated[
    tuple[PositiveInt, PositiveInt],
    Field(description="Minimum and maximum numbers of runs contributing a value to one unit."),
]


@choice_bearing()
class EffectsSupportedRegion(ClosedStrict):
    """Tested coded numeric ranges and categorical combinations for one response."""

    tested_ranges: dict[str, Bounds]
    tested_combinations: Annotated[
        list[dict[str, str]], NotAChoice("Lists categorical combinations of fitted units.")
    ]
    max_leverage: float


@choice_bearing()
class EffectsPredictionSupport(ClosedStrict):
    """Classify the setting against the fitted units of the predicted response."""

    status: Literal["tested", "untested", "outside_range", "hidden_extrapolation"]
    leverage: Annotated[FiniteFloat, NotAChoice("Reports the leverage of the prediction row.")]
    max_leverage: Annotated[FiniteFloat, NotAChoice("Reports the largest fitted unit leverage.")]
    factors: Annotated[
        tuple[str, ...], NotAChoice("Names factors outside the fitted range or combinations.")
    ] = Field(default=(), exclude_if=lambda value: not value)
    message: Annotated[str | None, NotAChoice("Explains support at the predicted setting.")] = (
        Field(default=None, exclude_if=lambda value: value is None)
    )


class EffectsPointPrediction(ClosedStrict):
    """Fitted mean and support on the reported response scale."""

    estimate: FiniteFloat
    confidence: Annotated[Bounds, NotAChoice("Reports the interval for the fitted mean.")]
    support: EffectsPredictionSupport
    runs_per_unit: Annotated[
        RunsPerUnit | None, NotAChoice("Minimum and maximum runs contributing to a fitted unit.")
    ] = Field(default=None, exclude_if=lambda value: value is None)


@choice_bearing()
class EffectsCandidatePrediction(EffectsPointPrediction):
    """Prediction and bounds for a candidate in its execution block."""

    prediction: Bounds
    one_sided: Bounds
    runs: Annotated[Literal[1], NotAChoice("Evaluates one new independent unit.")]
    block: Annotated[str | None, NotAChoice("Names the execution block for a blocked fit.")]


@choice_bearing()
class EffectsCandidateLimit(ClosedStrict):
    """The plan limit and the prediction bounds used to judge it, when available."""

    response_id: Annotated[UUID, NotAChoice("Identifies the limited response.")]
    label: Annotated[str, NotAChoice("Names the limited response.")]
    unit: Annotated[str | None, NotAChoice("Reports the response unit.")]
    lower: Annotated[FiniteFloat | None, NotAChoice("Echoes the declared lower limit.")]
    upper: Annotated[FiniteFloat | None, NotAChoice("Echoes the declared upper limit.")]
    verdict: Literal["pass", "fail", "unknown"]
    bounds: Bounds | None
    prediction: EffectsCandidatePrediction | None
    reason: Annotated[str | None, NotAChoice("Explains an unavailable prediction.")]


@choice_bearing()
class EffectsCandidate(ClosedStrict):
    """A searched setting and its prediction and limits for confirmation."""

    coded: dict[str, str | FiniteFloat]
    natural: Annotated[
        dict[str, str | DecimalRead], NotAChoice("Reports the same setting in natural units.")
    ]
    prediction: EffectsCandidatePrediction
    limits: list[EffectsCandidateLimit]
    on_leverage_boundary: Annotated[bool, NotAChoice("Flags the fitted leverage boundary.")]
    on_box_face: Annotated[bool, NotAChoice("Flags the tested numeric range boundary.")]


class EffectsCandidateRefusal(ClosedStrict):
    """Why a search returned no candidate for some or all blocks."""

    reason: Annotated[
        Literal[
            "execution_block_required",
            "limited_response_not_fitted",
            "no_feasible_setting",
            "prediction_interval_too_wide",
            "prediction_out_of_bounds",
            "split_plot_candidate_search",
            "exploratory_model",
        ],
        NotAChoice("Reports why a candidate is unavailable."),
    ]
    response_labels: Annotated[list[str], NotAChoice("Names the limited responses.")]
    response_runs_per_unit: Annotated[
        list[RunsPerUnit | None],
        NotAChoice("Reports fitted unit sizes for each limited response in label order."),
    ] = Field(default_factory=list, exclude_if=lambda value: not value)
    limited_response_ids: Annotated[
        list[UUID], NotAChoice("Identifies every response to check at a manually entered setting.")
    ] = Field(default_factory=list, exclude_if=lambda value: not value)
    blocks: Annotated[list[str], NotAChoice("Identifies named blocks where the search failed.")] = (
        Field(default_factory=list, exclude_if=lambda value: not value)
    )
    out_of_bounds_blocks: Annotated[
        list[str],
        NotAChoice("Identifies named blocks with an optimum outside the numeric range."),
    ] = Field(default_factory=list, exclude_if=lambda value: not value)


@choice_bearing()
class EffectsBlockSpread(ClosedStrict):
    """The largest block margin difference or ratio and its residual SD multiple."""

    difference: Annotated[FiniteFloat | None, NotAChoice("Reports the raw-scale difference.")]
    ratio: Annotated[FiniteFloat | None, NotAChoice("Reports the ratio of the log-scale margins.")]
    residual_sd_multiple: Annotated[
        FiniteFloat | None, NotAChoice("Reports the multiple, null for a zero residual SD.")
    ]


_CANONICAL_OUTPUT = NotAChoice("Reports the canonical analysis of the fitted surface.")


class EffectsStationaryCoordinate(ClosedStrict):
    """A stationary coordinate and its position relative to the planned range."""

    factor: Annotated[str, _CANONICAL_OUTPUT]
    coded: Annotated[FiniteFloat, _CANONICAL_OUTPUT]
    natural: Annotated[DecimalRead, _CANONICAL_OUTPUT]
    in_range: Annotated[bool, _CANONICAL_OUTPUT]


class EffectsStationarySurface(ClosedStrict):
    """The stationary point at one combination of categorical levels."""

    levels: Annotated[list[str], _CANONICAL_OUTPUT]
    stationary_point: Annotated[list[EffectsStationaryCoordinate] | None, _CANONICAL_OUTPUT]


class EffectsCanonicalAnalysis(ClosedStrict):
    """Shared curvature and stationary points of a fitted quadratic."""

    classification: Annotated[SurfaceClass, _CANONICAL_OUTPUT]
    entered_classification: Annotated[
        SurfaceClass | None,
        NotAChoice("Reports the classification on the entered levels if it differs."),
    ] = Field(default=None, exclude_if=lambda value: value is None)
    eigenvalues: Annotated[list[FiniteFloat], _CANONICAL_OUTPUT]
    surfaces: list[EffectsStationarySurface]


class EffectsFittedGrid(ClosedStrict):
    """Fitted values over one or two numeric axes, in rows of the first axis."""

    factors: Annotated[list[str], NotAChoice("Names the plotted factors.")] = Field(
        min_length=1, max_length=2
    )
    axes: Annotated[list[list[FiniteFloat]], NotAChoice("Reports the plotted factor levels.")]
    estimates: Annotated[
        list[FiniteFloat | None], NotAChoice("Reports fitted values at the plotted levels.")
    ]
