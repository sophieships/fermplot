"""Report Effects support and confirmation candidates using each response's fit."""

import math
from collections.abc import Mapping
from uuid import UUID

from app.core.choice_records import choice_record
from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsFit, ResponseEffects
from app.schemas.study_effects_candidates import (
    EffectsBlockSpread,
    EffectsCandidate,
    EffectsCandidateLimit,
    EffectsCandidatePrediction,
    EffectsCandidateRefusal,
    EffectsSupportedRegion,
)
from app.schemas.study_effects_prediction import EffectsPredictionLimit, PredictionUnavailable
from app.services.effects.fit.optimum import (
    ResponseConstraint,
    SettingOptimum,
    search_optima,
    supports_optimum_search,
)
from app.services.effects.fit.predictions import (
    EffectsPredictor,
    SettingPrediction,
    block_spread,
    limit_verdict,
)


def supported_region(predictor: EffectsPredictor) -> EffectsSupportedRegion:
    """Describe the numeric ranges and categorical combinations of the fitted units."""
    region = predictor.region
    names = region.design.factors
    return EffectsSupportedRegion(
        tested_ranges=dict(zip((names[i] for i in region.numeric), region.bounds, strict=True)),
        tested_combinations=[
            dict(zip((names[i] for i in region.categorical), levels, strict=True))
            for levels in sorted(region.points)
        ],
        max_leverage=region.max_leverage,
    )


def block_spread_payload(predictor: EffectsPredictor) -> EffectsBlockSpread | None:
    """Report a material spread, with null for the infinite exact-fit multiple."""
    spread = block_spread(predictor.design, predictor.fit)
    if spread is None:
        return None
    multiple = spread["residual_sd_multiple"]
    return EffectsBlockSpread(
        difference=spread.get("difference"),
        ratio=spread.get("ratio"),
        residual_sd_multiple=multiple if math.isfinite(multiple) else None,
    )


def _prediction_payload(
    prediction: SettingPrediction, predictor: EffectsPredictor
) -> EffectsCandidatePrediction:
    return EffectsCandidatePrediction.model_validate(
        {**prediction, "runs_per_unit": predictor.runs_per_unit}
    )


def unavailable_prediction_reason(response: ResponseEffects) -> PredictionUnavailable:
    """Use the Effects refusal, withheld reason, or exploratory screening reason."""
    if response.refusal is not None:
        return response.refusal.reason
    if isinstance(response.fit, EffectsFit) and response.fit.whole_plot_error is not None:
        return "split_plot_prediction"
    return response.withheld or "exploratory_screening"


def response_limit_verdict(
    limit: AnalysisPlanResponseLimit, prediction: SettingPrediction | None
) -> EffectsPredictionLimit:
    """Judge the limit with the prediction's bounds or report an unknown verdict."""
    if prediction is None:
        return EffectsPredictionLimit(
            lower=limit.lower, upper=limit.upper, verdict="unknown", bounds=None
        )
    return EffectsPredictionLimit(
        lower=limit.lower,
        upper=limit.upper,
        **limit_verdict(prediction, lower=limit.lower, upper=limit.upper),
    )


def _limit_payload(
    limit: AnalysisPlanResponseLimit,
    response: ResponseEffects,
    predictor: EffectsPredictor,
    limited: EffectsPredictor | None,
    optimum: SettingOptimum,
) -> EffectsCandidateLimit:
    block = optimum["prediction"]["block"]
    prediction = None
    reason = None
    if limited is None:
        reason = unavailable_prediction_reason(response)
    elif not predictor.shares_block(limited, block):
        reason = "execution_block_not_fitted"
    elif limited is predictor:
        prediction = optimum["prediction"]
    else:
        prediction = limited.predict(optimum["coded"], block=block)
    verdict = response_limit_verdict(limit, prediction)
    unsupported = prediction is not None and prediction["support"]["status"] not in (
        "tested",
        "untested",
    )
    return EffectsCandidateLimit(
        response_id=response.response_id,
        label=response.label,
        unit=response.output_unit.symbol if response.output_unit is not None else None,
        lower=limit.lower,
        upper=limit.upper,
        verdict="unknown" if unsupported else verdict.verdict,
        bounds=verdict.bounds,
        prediction=_prediction_payload(prediction, limited)
        if prediction is not None and limited is not None
        else None,
        reason=reason,
    )


def _candidate_refused(
    response: ResponseEffects, fit: EffectsFit, refusal: EffectsCandidateRefusal
) -> ResponseEffects:
    return response.model_copy(
        update={"fit": fit.model_copy(update={"candidate_refusal": refusal})}
    )


def report_candidates(
    response: ResponseEffects,
    objective: ResponseObjective | None,
    responses: Mapping[UUID, ResponseEffects],
    predictors: Mapping[UUID, EffectsPredictor],
    limits: Mapping[UUID, AnalysisPlanResponseLimit],
    *,
    constrain: bool = False,
) -> ResponseEffects:
    """Return the response with its candidates and limit verdicts or search refusal."""
    fit = response.fit
    if not isinstance(fit, EffectsFit):
        return response
    predictor = predictors[response.response_id]
    if not supports_optimum_search(predictor.design, fit.model, objective):
        return response
    limited = [responses[identity] for identity in limits if identity in responses]
    if constrain and (missing := limits.keys() - predictors.keys()):
        return _candidate_refused(
            response,
            fit,
            EffectsCandidateRefusal(
                reason="limited_response_not_fitted",
                limited_response_ids=list(limits),
                response_labels=[item.label for item in limited if item.response_id in missing],
            ),
        )

    constraints = [
        ResponseConstraint(predictors[identity], limit)
        for identity, limit in limits.items()
        if constrain
    ]
    too_wide = [item for item in constraints if item.interval_too_wide()]
    if too_wide:
        return _candidate_refused(
            response,
            fit,
            EffectsCandidateRefusal(
                reason="prediction_interval_too_wide",
                limited_response_ids=list(limits),
                response_labels=[responses[item.limit.response_id].label for item in too_wide],
                response_runs_per_unit=[item.predictor.runs_per_unit for item in too_wide],
            ),
        )

    design = predictor.design
    blocks = design.variables[0] if design.blocked else (None,)
    unlabeled = design.blocked and None in blocks
    unsuccessful: list[str] = []
    for block in blocks:
        if design.blocked and block is None:
            continue
        optima = search_optima(
            design,
            predictor.fit,
            predictor.settings,
            model=fit.model,
            objective=objective,
            limits=constraints,
            block=block,
        )
        if not optima and block is not None:
            unsuccessful.append(block)
        for optimum in optima.values():
            fit.candidates.append(
                EffectsCandidate(
                    coded=optimum["coded"],
                    natural=optimum["natural"],
                    prediction=_prediction_payload(optimum["prediction"], predictor),
                    limits=[
                        _limit_payload(
                            limits[item.response_id],
                            item,
                            predictor,
                            predictors.get(item.response_id),
                            optimum,
                        )
                        for item in limited
                    ],
                    on_leverage_boundary=optimum["on_leverage_boundary"],
                    on_box_face=optimum["on_box_face"],
                )
            )
    if unlabeled or unsuccessful or (constraints and not fit.candidates):
        response = _candidate_refused(
            response,
            fit,
            EffectsCandidateRefusal(
                reason="execution_block_required" if unlabeled else "no_feasible_setting",
                limited_response_ids=list(limits),
                response_labels=[item.label for item in limited] if constraints else [],
                response_runs_per_unit=[item.predictor.runs_per_unit for item in constraints],
                blocks=unsuccessful,
            ),
        )
    if fit.candidates:
        search = "SLSQP with response limits" if constraints else "SLSQP"
        response.choices.extend(
            [
                choice_record("effects_prediction_interval", 1 - fit.test_level),
                choice_record("effects_optimum_search", search),
            ]
        )
        if limited:
            response.choices.append(
                choice_record("effects_limit_verdict", "One new unit per response")
            )
    return response
