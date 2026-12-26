"""Check settings using the objective and every active limit in one Effects read."""

from app.core.response_objective import ResponseObjective
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.study_effects import EffectsFit
from app.schemas.study_effects_equipment import (
    EffectsEquipmentRead,
    EquipmentCheck,
    EquipmentGrid,
    EquipmentGridRequest,
    EquipmentInputError,
    EquipmentSettingRequest,
)
from app.services.effects.fit import (
    ResponseConstraint,
    check_equipment_setting,
    search_equipment_grid,
)
from app.services.effects.retained.inputs import EffectsInputs, fit_effects


def check_effects_equipment(
    inputs: EffectsInputs, request: EquipmentSettingRequest | EquipmentGridRequest
) -> EffectsEquipmentRead:
    """Run an equipment check only for the exact participant inputs shown in Effects."""
    fitted = fit_effects(inputs, purpose="equipment")
    read = fitted.effects
    target = request.response_id
    plan = inputs.plan
    binding = read.equipment.get(target)
    if plan is None or binding is None:
        missing = [
            item.label
            for item in inputs.study.responses
            if plan and item.id in plan.response_limits and item.id not in fitted.predictors
        ]
        raise Refusal(
            RefusalKind.INVALID,
            "effects_equipment_unavailable",
            message=(
                f"Reload Effects. Current fits are required for {', '.join(missing)}."
                if missing
                else "Reload Effects. Choose a numeric, independent fit with a maximize "
                "or minimize objective."
            ),
        )
    if request.inputs_digest != binding.inputs_digest:
        raise Refusal(
            RefusalKind.CONFLICT,
            "effects_equipment_stale",
            message="The analysis changed. Reload Effects before checking these settings.",
        )
    predictor = fitted.predictors[target]
    block = request.execution_block
    if (block is not None or binding.block_required) and not predictor.has_execution_block(block):
        raise Refusal(
            RefusalKind.INVALID,
            "invalid_equipment_input",
            message="Choose a fitted execution block for this response.",
        )
    factors = read.factor_ids
    values = request.axes if isinstance(request, EquipmentGridRequest) else request.setting
    if values.keys() != set(factors.values()):
        raise Refusal(
            RefusalKind.INVALID,
            "invalid_equipment_input",
            message="Supply values for every fitted factor using its factor ID.",
        )
    constraints = [
        ResponseConstraint(fitted.predictors[key], limit)
        for key, limit in plan.response_limits.items()
    ]
    result: EquipmentCheck | EquipmentGrid
    try:
        if isinstance(request, EquipmentGridRequest):
            fit = next(item.fit for item in read.responses if item.response_id == target)
            if not isinstance(fit, EffectsFit) or fit.model != "full_quadratic":
                raise Refusal(
                    RefusalKind.INVALID,
                    "effects_equipment_unavailable",
                    message="Searching equipment increments requires a full quadratic fit.",
                )
            result = search_equipment_grid(
                predictor,
                constraints,
                {name: request.axes[key] for name, key in factors.items()},
                objective=ResponseObjective(binding.objective),
                execution_block=block,
            )
        else:
            result = check_equipment_setting(
                predictor,
                constraints,
                {name: request.setting[key].value for name, key in factors.items()},
                half_widths={
                    name: request.setting[key].half_width for name, key in factors.items()
                },
                execution_block=block,
            )
    except EquipmentInputError as exc:
        raise Refusal(RefusalKind.INVALID, "invalid_equipment_input", message=str(exc)) from exc
    return EffectsEquipmentRead(
        response_id=target,
        inputs_digest=binding.inputs_digest,
        execution_block=block,
        limited_responses={
            item.id: item.label
            for item in inputs.study.responses
            if item.id in plan.response_limits
        },
        limit_runs_per_unit={
            key: fitted.predictors[key].runs_per_unit for key in plan.response_limits
        },
        result=result,
    )
