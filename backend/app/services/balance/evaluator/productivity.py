"""Evaluate productivity on the same harvest clock and prior tolerance as titer."""

from dataclasses import replace
from math import isfinite
from uuid import UUID

from app.core.analysis_event_choices import event_value_tolerance_by_source
from app.core.elapsed import event_match_bounds
from app.schemas.balance_specs import ProductivityCalculation
from app.schemas.response_templates import HARVEST_TITER
from app.schemas.retained_balance_results import ProductivityEvidence
from app.services.balance.evaluator.evaluation import BalanceEvaluation
from app.services.balance.evaluator.results import BalanceReduction, BalanceResult, refused
from app.services.balance.kernel import (
    ReactorRecord,
    Refusal,
    RefusalReason,
    Series,
    productivity_balance,
)
from app.services.balance.run_facts import RunFacts
from app.services.scientific_methods import (
    REASON_OUTCOME,
    Outcome,
    ReasonCode,
    ResolvedEventInstant,
    ResolvedInterval,
    Unresolved,
)


def productivity_refusal(
    result: BalanceResult, facts: RunFacts, harvest: ResolvedEventInstant | Unresolved | None
) -> BalanceResult | None:
    """Explain why the run cannot supply a final harvest for productivity."""
    if facts.operation_mode in {"continuous", "perfusion"}:
        return refused(
            result, Refusal(RefusalReason.PRODUCTIVITY_OUTFLOW_MISSING), "operation_mode"
        )
    if isinstance(harvest, ResolvedEventInstant):
        return None
    reason = harvest.reason if isinstance(harvest, Unresolved) else ReasonCode.EVENT_MISSING
    return replace(result, reason=reason, outcome=REASON_OUTCOME[reason], role="final_harvest")


def _production_start(evaluation: BalanceEvaluation) -> tuple[UUID | None, str | None]:
    window = evaluation.spec.selection.window
    if window.kind != "event_span":
        return None, None
    instance = evaluation.inputs["concentration"].window_instance
    assert isinstance(instance, ResolvedInterval) and instance.event_ids is not None
    event_id = instance.event_ids[0]
    selector = window.start
    kind = (
        selector.event_kind
        if selector.policy == "unique_event_kind:v1"
        else next(
            item.event_kind
            for item in selector.bindings
            if item.run_id == evaluation.inputs["concentration"].run_id
        )
    )
    return event_id, kind


def reduce_productivity(
    evaluation: BalanceEvaluation,
    record: ReactorRecord,
    start: float,
    end: float,
    calculation: ProductivityCalculation,
) -> BalanceReduction | Refusal:
    """Combine the product amount balance with its volume-time denominator."""
    if calculation.product_matrix == "supernatant":
        volume = evaluation.facts.volume
        if volume is None or volume.liquid_fraction is None:
            return Refusal(RefusalReason.LIQUID_FRACTION_MISSING)
        (species,) = record.concentrations_g_per_l
        if record.opening is not None and record.opening.inoculation_hours is not None:
            hours = record.opening.inoculation_hours
            record = replace(
                record,
                liquid_fractions={species: Series((hours, end), (volume.liquid_fraction,) * 2)},
            )

    source = evaluation.spec.inputs["concentration"].source_kind
    tolerance = event_value_tolerance_by_source(source, "")
    first, _ = event_match_bounds(end, tolerance, HARVEST_TITER.selection)
    parameters = calculation.parameters
    reduced = productivity_balance(record, start, end, parameters, first_harvest_reading=first)
    if isinstance(reduced, Refusal):
        return reduced
    if reduced is None:
        return BalanceReduction(
            Outcome.MISSING, None, None, None, ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE
        )
    balance, denominator, share = reduced
    assert balance.net_formation_g is not None
    value = balance.net_formation_g / denominator
    if not isfinite(value):
        return Refusal(RefusalReason.OUT_OF_RANGE, species=balance.species)
    start_id, start_kind = _production_start(evaluation)
    return BalanceReduction(
        Outcome.VALUE,
        value,
        balance.start_hours,
        balance.end_hours,
        opening_amount=balance.opening_amount,
        volume_correction=balance.volume_correction,
        volume_warning=balance.volume_warning,
        sample_share_warnings=balance.sample_share_warnings,
        productivity=ProductivityEvidence(
            sample_share=share,
            turnaround_label=None if parameters.variant == "whole_cycle" else "excludes turnaround",
            start_event_id=start_id,
            start_event_kind=start_kind,
        ),
    )
