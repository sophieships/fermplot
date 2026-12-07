"""Reconstruct balance inputs and summarize their repeats and time conflicts."""

from collections import Counter
from collections.abc import Iterable
from typing import cast
from uuid import UUID

from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.retained_balance import (
    BalanceInputSnapshot,
    BalanceSnapshotContext,
    RetainedRepeatDisagreement,
    RetainedRepeatGroup,
    RetainedRepeatReading,
)
from app.schemas.retained_inputs import ResolverReason, RetainedObservation
from app.services.balance_clock import MICROSECONDS_PER_HOUR, time_key
from app.services.balance_repeats import (
    BalanceEvaluationInput,
    BalanceObservation,
    reduce_assay_repeats,
)
from app.services.reactor_inputs import classify_balance_observations
from app.services.retained_publication import _ChunkWriter
from app.services.retained_records import _observation, resolved_window_instance
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_methods import Observation, ResolvedAcquisition, Unresolved
from app.services.scientific_outcomes import ReasonCode


def balance_observation(record: RetainedObservation) -> Observation:
    """Recover the evaluator observation and its repeat identity from a retained record."""
    observation = _observation(record)
    if record.assay_result_id is None:
        return observation
    if record.sample_id is None or record.sample_code is None:
        error = RetainedStorageError("retained_balance_sample_identity")
        error.add_note(
            f"Assay {record.assay_result_id}: "
            f"sample_id={record.sample_id}, sample_code={record.sample_code!r}"
        )
        raise error
    origin = record.origin
    return BalanceObservation(
        origin_id=str(record.assay_result_id),
        acquisition_id=observation.acquisition_id,
        quality=observation.quality,
        value=observation.value,
        time_hours=observation.time_hours,
        censoring=record.censoring,
        sample_id=record.sample_id,
        sample_code=record.sample_code,
        aliquot=origin.aliquot if origin and origin.kind == "assay_result" else None,
        injection=origin.injection if origin and origin.kind == "assay_result" else None,
    )


def balance_advisory(context: BalanceSnapshotContext) -> float:
    """Read the advisory supplied by the frozen convention."""
    advisory = context.convention.repeat_relative_difference
    if advisory is None:
        error = RetainedStorageError("retained_balance_convention")
        error.add_note(
            f"Convention {context.convention_version}: repeat_relative_difference={advisory}"
        )
        raise error
    return advisory


def balance_input(
    context: BalanceSnapshotContext, key: str, observations: Iterable[Observation]
) -> BalanceEvaluationInput:
    """Rebuild one evaluator input using only the resolved snapshot and observation bytes."""
    info = context.inputs[key]
    approval = cast(PilotMetricApproval, info.plan.consumed_approval)
    reason = info.reason or info.acquisition_reason
    if reason is not None:
        acquisition = Unresolved(reason)
    elif info.acquisition is not None:
        acquisition = ResolvedAcquisition(info.acquisition.id)
    else:
        error = RetainedStorageError("retained_balance_acquisition")
        error.add_note(f"Input {key!r}: acquisition=None, reason=None")
        raise error
    return BalanceEvaluationInput(
        run_id=context.run_id,
        acquisition=acquisition,
        values_unit_id=Unresolved(info.output_unit_reason)
        if info.output_unit_reason
        else info.basis_unit_id,
        window_instance=resolved_window_instance(info.window),
        observations=() if reason else observations,
        repeat_limit=approval.repeat_limit,
        repeat_advisory_threshold=balance_advisory(context),
    )


def _reading(given: BalanceObservation) -> RetainedRepeatReading:
    return RetainedRepeatReading(
        assay_result_id=UUID(given.origin_id),
        sample_code=given.sample_code,
        aliquot=given.aliquot,
        injection=given.injection,
        value=cast(float, given.value),
    )


def _repeats(
    context: BalanceSnapshotContext,
    key: str,
    observations: list[Observation],
    opening_hours: float | None,
) -> BalanceInputSnapshot:
    info = context.inputs[key]
    if info.reason is not None or not observations:
        return info
    resolved = balance_input(context, key, observations)
    low = info.window.start_hours if info.window.start_hours is not None else -float("inf")
    high = info.window.end_hours if info.window.end_hours is not None else float("inf")
    if opening_hours is not None:
        low = min(opening_hours, high)
    _, admitted, _ = classify_balance_observations(
        resolved,
        frozenset(context.spec.selection.quality),
        (low, high),
        online=False,
        logged=False,
        allow_left_censored=True,
    )
    reduced = reduce_assay_repeats(
        admitted, limit=resolved.repeat_limit, advisory_threshold=resolved.repeat_advisory_threshold
    )
    groups = tuple(
        RetainedRepeatGroup(
            time_hours=g.time_hours, value=g.value, readings=tuple(_reading(r) for r in g.readings)
        )
        for g in reduced.groups
    )
    disagreements = tuple(
        RetainedRepeatDisagreement(
            time_hours=d.time_hours,
            level=d.level,
            withheld=d.withheld,
            relative_spread=str(d.relative_spread) if d.relative_spread is not None else None,
            readings=tuple(_reading(r) for r in d.readings),
        )
        for d in reduced.disagreements
    )
    return info.model_copy(
        update={
            "repeat_groups": groups,
            "repeat_disagreements": disagreements,
            "reason": ReasonCode.REPEATS_DISAGREE
            if any(d.withheld for d in disagreements)
            else None,
        }
    )


def _collect(
    info: BalanceInputSnapshot,
    records: Iterable[RetainedObservation],
    writer: _ChunkWriter | None,
) -> tuple[BalanceInputSnapshot, list[Observation]]:
    counts: Counter[ResolverReason] = Counter()
    assays: list[Observation] = []
    seen: set[int] = set()
    repeated: int | None = None
    count = 0
    for record in records:
        count += 1
        if writer is not None:
            writer.append(record)
        if record.exclusion:
            counts[record.exclusion] += 1
        elif record.assay_result_id is not None:
            assays.append(balance_observation(record))
        elif record.quality != "bad":
            coordinate = time_key(record.evaluation_time_hours.decode())
            if coordinate is not None:
                if coordinate in seen and (repeated is None or coordinate < repeated):
                    repeated = coordinate
                seen.add(coordinate)
    return info.model_copy(
        update={
            "selected_count": count,
            "resolver_exclusions": dict(counts),
            "reason": ReasonCode.REPEATED_TIME if repeated is not None else info.reason,
            "repeated_time_hours": repeated / MICROSECONDS_PER_HOUR
            if repeated is not None
            else None,
        }
    ), assays
