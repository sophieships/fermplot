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
from app.services.effects.fit.optimum import search_optima, supports_optimum_search
from app.services.effects.fit.predictions import (
    EffectsPredictor,
    FittedRegion,
    SettingPrediction,
    block_spread,
    limit_verdict,
)


def supported_region(predictor: EffectsPredictor) -> EffectsSupportedRegion:
    """Describe the numeric ranges and categorical combinations of the fitted units."""
    region = FittedRegion(predictor.design, predictor.fit, predictor.settings)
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


def _prediction_payload(prediction: SettingPrediction) -> EffectsCandidatePrediction:
    assert prediction["runs"] == 1 and prediction["block"] is None
    return EffectsCandidatePrediction.model_validate(prediction)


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
    prediction: SettingPrediction | None,
) -> EffectsCandidateLimit:
    verdict = response_limit_verdict(limit, prediction)
    return EffectsCandidateLimit(
        response_id=response.response_id,
        label=response.label,
        unit=response.output_unit.symbol if response.output_unit is not None else None,
        lower=limit.lower,
        upper=limit.upper,
        verdict=verdict.verdict,
        bounds=verdict.bounds,
        prediction=_prediction_payload(prediction) if prediction is not None else None,
        reason=unavailable_prediction_reason(response) if prediction is None else None,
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
                response_labels=[item.label for item in limited if item.response_id in missing],
            ),
        )

    def constraint_slack(setting: Mapping[str, str | float]) -> float:
        return min(
            _limit_slack(limit, predictors[identity].predict(setting))
            for identity, limit in limits.items()
        )

    optima = search_optima(
        predictor.design,
        predictor.fit,
        predictor.settings,
        model=fit.model,
        objective=objective,
        constraint=constraint_slack if constrain and limits else None,
    )
    if constrain and limits and not optima:
        return _candidate_refused(
            response,
            fit,
            EffectsCandidateRefusal(
                reason="no_feasible_setting",
                response_labels=[item.label for item in limited],
            ),
        )
    for optimum in optima.values():
        verdicts = []
        for item in limited:
            identity = item.response_id
            if identity == response.response_id:
                prediction = optimum["prediction"]
            elif identity in predictors:
                prediction = predictors[identity].predict(optimum["coded"])
            else:
                prediction = None
            verdicts.append(_limit_payload(limits[identity], item, prediction))
        fit.candidates.append(
            EffectsCandidate(
                coded=optimum["coded"],
                natural=optimum["natural"],
                prediction=_prediction_payload(optimum["prediction"]),
                limits=verdicts,
                on_leverage_boundary=optimum["on_leverage_boundary"],
                on_box_face=optimum["on_box_face"],
            )
        )
    if fit.candidates:
        search = "SLSQP with response limits" if constrain and limits else "SLSQP"
        response.choices.extend(
            [
                choice_record("effects_prediction_interval", 1 - fit.test_level),
                choice_record("effects_optimum_search", search),
            ]
        )
        if limited:
            response.choices.append(choice_record("effects_limit_verdict", "One new run"))
    return response


def _limit_slack(limit: AnalysisPlanResponseLimit, prediction: SettingPrediction) -> float:
    if prediction["support"]["status"] not in ("tested", "untested"):
        return -1.0
    bounds = limit_verdict(prediction, lower=limit.lower, upper=limit.upper)["bounds"]
    lower = (
        math.inf if limit.lower is None else (bounds[0] - limit.lower) / max(1, abs(limit.lower))
    )
    upper = (
        math.inf if limit.upper is None else (limit.upper - bounds[1]) / max(1, abs(limit.upper))
    )
    return min(lower, upper) - 1e-9
