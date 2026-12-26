"""Decode and report a prediction for one Effects response."""

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal, DecimalException
from uuid import UUID

import numpy as np

from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.analysis_plans import AnalysisPlanResponseLimit
from app.schemas.study_effects import EffectsNumericCoding, ResponseEffects
from app.schemas.study_effects_prediction import (
    EffectsNamedPrediction,
    EffectsPredictionRead,
)
from app.services.effects.fit.candidates import (
    block_spread_payload,
    response_limit_verdict,
    unavailable_prediction_reason,
)
from app.services.effects.fit.design import coded_value
from app.services.effects.fit.predictions import EffectsPredictor, SettingSupport

_NUMERIC_INVALID = "Give a finite decimal value in the factor's planned units."


def _incomplete_setting() -> Refusal:
    return Refusal(
        RefusalKind.INVALID,
        "setting_incomplete",
        message="Give one setting for each fitted factor using its factor ID.",
    )


def setting_values(entries: Sequence[str]) -> dict[UUID, str]:
    """Decode a named setting for both scope checks and prediction."""
    values: dict[UUID, str] = {}
    for entry in entries:
        key, separator, value = entry.partition(":")
        try:
            factor_id = UUID(key)
        except ValueError as exc:
            raise _incomplete_setting() from exc
        if not separator or factor_id in values:
            raise _incomplete_setting()
        values[factor_id] = value
    return values


def _numeric(value: str, name: str, coding: EffectsNumericCoding) -> tuple[Decimal, float]:
    try:
        natural = Decimal(value)
        coded = coded_value(coding, natural) if natural.is_finite() else math.nan
    except DecimalException as exc:
        raise Refusal(
            RefusalKind.INVALID, "invalid_numeric_setting", message=_NUMERIC_INVALID, factor=name
        ) from exc
    if not math.isfinite(coded):
        raise Refusal(
            RefusalKind.INVALID, "invalid_numeric_setting", message=_NUMERIC_INVALID, factor=name
        )
    return natural, coded


def _support_message(support: SettingSupport) -> str:
    match support["status"]:
        case "tested":
            return "Run design point."
        case "untested":
            return support["message"]
        case "outside_range":
            return f"Outside tested ranges or combinations: {', '.join(support['factors'])}."
        case "hidden_extrapolation":
            return (
                f"Hidden extrapolation. Leverage {support['leverage']:.6g} exceeds "
                f"the fitted maximum {support['max_leverage']:.6g}."
            )


def named_prediction(
    response: ResponseEffects,
    predictor: EffectsPredictor | None,
    limit: AnalysisPlanResponseLimit | None,
    factor_ids: Mapping[str, UUID],
    setting: Sequence[str],
    block: str | None,
) -> EffectsPredictionRead:
    """Check the setting against the fitted design, then predict and judge its limit."""
    if predictor is None:
        return EffectsPredictionRead(
            response_id=response.response_id,
            inputs_digest=response.inputs_digest,
            reason=unavailable_prediction_reason(response),
            prediction=None,
            limit=response_limit_verdict(limit, None) if limit is not None else None,
            blocks_differ=None,
        )
    design = predictor.design
    values = setting_values(setting)
    if values.keys() != {factor_ids[name] for name in design.factors}:
        raise _incomplete_setting()
    if block is not None and not predictor.has_execution_block(block):
        raise Refusal(
            RefusalKind.INVALID,
            "block_unknown",
            message="Choose a block used by this response's fit.",
            block=block,
        )
    natural: dict[str, Decimal | str] = {}
    coded: dict[str, float | str] = {}
    for name, levels in zip(design.factors, design.levels, strict=True):
        value = values[factor_ids[name]]
        coding = design.coding[name]
        if isinstance(coding, EffectsNumericCoding):
            natural[name], coded[name] = _numeric(value, name, coding)
        elif value in levels:
            natural[name] = coded[name] = value
        else:
            raise Refusal(
                RefusalKind.INVALID,
                "level_not_designed",
                message="Choose a designed level.",
                factor=name,
                level=value,
            )
    try:
        with np.errstate(over="raise", invalid="raise"):
            if design.blocked and block is None:
                execution = None
                result = predictor.evaluate(coded).mean()
            else:
                execution = predictor.predict(coded, block=block)
                result = execution
        interval = execution["prediction"] if execution else None
        one_sided = execution["one_sided"] if execution else None
        support = result["support"]
        predictor.check_physical_range(support, [natural])
        numbers = (
            result["estimate"],
            *result["confidence"],
            *(interval or ()),
            *(one_sided or ()),
            support["leverage"],
            support["max_leverage"],
        )
        if not all(map(math.isfinite, numbers)):
            raise FloatingPointError("Nonfinite named prediction")
    except (FloatingPointError, OverflowError) as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "prediction_out_of_bounds",
            message="The prediction exceeds the numeric range.",
        ) from exc
    support["message"] = _support_message(support)
    return EffectsPredictionRead(
        response_id=response.response_id,
        inputs_digest=response.inputs_digest,
        reason=None,
        prediction=EffectsNamedPrediction.model_validate(
            {
                **result,
                "prediction": interval,
                "one_sided": one_sided,
                "runs": 1 if execution else None,
                "runs_per_unit": predictor.runs_per_unit,
                "block": block if execution is not None else "Average of blocks",
                "natural": natural,
                "coded": coded,
            }
        ),
        limit=response_limit_verdict(limit, execution) if limit is not None else None,
        blocks_differ=block_spread_payload(predictor),
    )
