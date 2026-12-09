"""Reconstruct balance inputs and summarize their repeats and time conflicts."""

import math
from collections import Counter
from collections.abc import Iterable
from fractions import Fraction
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.feed_rates import FEED_RATES
from app.core.quantity_kinds import CELL_DENSITY_ROOT, REPORTED_IVCD_ROOT
from app.models.domain import MeasurementType, Unit
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.gas_specs import GAS_INPUT_UNITS
from app.schemas.retained_balance import (
    BalanceInputSnapshot,
    BalanceSnapshotContext,
    RetainedRepeatDisagreement,
    RetainedRepeatGroup,
    RetainedRepeatReading,
)
from app.schemas.retained_inputs import ResolverReason, RetainedObservation
from app.schemas.scientific_specs import SpecOutput
from app.services.balance.evaluator import (
    BalanceEvaluationInput,
    BalanceObservation,
    classify_balance_observations,
    reduce_assay_repeats,
)
from app.services.balance_clock import MICROSECONDS_PER_HOUR, time_key
from app.services.retained_publication import _ChunkWriter
from app.services.retained_records import _observation, resolved_window_instance
from app.services.retained_snapshot import titer_unit
from app.services.retained_storage import RetainedStorageError
from app.services.scientific_catalog import gas_fraction_factor
from app.services.scientific_methods import Observation, ResolvedAcquisition, Unresolved
from app.services.scientific_outcomes import ReasonCode
from app.services.species_conversion import load_species_rows, root_pair, species_basis
from app.services.species_rules import composition
from app.services.unit_conversion import conversion_root

_BASIS = {
    "concentration": "g/L",
    "cumulative_volume_withdrawn": "L",
    "cumulative_volume_delivered": "L",
    "cumulative_amount_delivered": "g",
    "cumulative_amount_removed": "g",
    "cumulative_mass_delivered": "g",
    "bottle_mass": "g",
    "vessel_mass": "g",
    "density": "g/L",
}


def balance_basis(
    db: Session,
    metric: MeasurementType,
    approval: PilotMetricApproval,
    units: dict[UUID, Unit],
    *,
    cell_basis: bool,
) -> tuple[SpecOutput, Fraction | None]:
    """Resolve the calculation unit and any molar-to-mass factor."""
    canonical = units[approval.canonical_unit_id]
    kind = metric.quantity_kind or ""
    root = conversion_root(canonical).symbol
    symbol = (
        root
        if cell_basis and root in (CELL_DENSITY_ROOT, REPORTED_IVCD_ROOT)
        else GAS_INPUT_UNITS.get(kind) or _BASIS.get(kind)
    )
    if kind in FEED_RATES:
        target = units.get(metric.default_unit_id)
    else:
        target = titer_unit(units, symbol) if symbol is not None else canonical
    if target is None:
        raise RetainedStorageError("retained_balance_basis_missing")
    pair = root_pair(root, conversion_root(target).symbol)
    factor = gas_fraction_factor(canonical, target)
    if pair is not None and pair.to_mass:
        rows = load_species_rows(
            db, {code for code in (metric.species, metric.reported_as) if code is not None}
        )
        basis = species_basis(
            metric.species,
            metric.reported_as,
            {code: composition(row) for code, row in rows.items()},
        )
        factor = pair.grams_per_molar_unit(basis.molar_mass)
    return SpecOutput(unit_id=target.id), factor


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
    approval = info.plan.consumed_approval
    reason = info.reason or info.acquisition_reason
    if reason is ReasonCode.REPEATS_DISAGREE:
        reason = None
    if info.acquisition_reason is not None:
        acquisition = Unresolved(info.acquisition_reason)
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
        if info.output_unit_reason is not None
        else info.basis_unit_id,
        window_instance=resolved_window_instance(info.window),
        observations=() if reason is not None else observations,
        repeat_limit=approval.repeat_limit,
        repeat_advisory_threshold=balance_advisory(context),
        resolver_reason=reason,
        resolver_time_hours=info.repeated_time_hours,
    )


def _reading(given: BalanceObservation) -> RetainedRepeatReading:
    return RetainedRepeatReading(
        assay_result_id=UUID(given.origin_id),
        sample_code=given.sample_code,
        aliquot=given.aliquot,
        injection=given.injection,
        value=cast(float, given.value),
    )


def snapshot_repeats(
    context: BalanceSnapshotContext,
    key: str,
    observations: list[Observation],
    opening_hours: float | None,
) -> BalanceInputSnapshot:
    """Attach the pooled assay groups and disagreements to a snapshot input."""
    info = context.inputs[key]
    if info.reason is not None or not observations:
        return info
    resolved = balance_input(context, key, observations)
    low = info.window.start_hours if info.window.start_hours is not None else -float("inf")
    high = info.window.end_hours if info.window.end_hours is not None else float("inf")
    if info.harvest is not None:
        if info.harvest.event_hours is None:
            return info
        high = info.harvest.event_hours
        if info.window.kind == "event_span":
            opening_hours = None
    if opening_hours is not None:
        low = min(opening_hours, high)
    _, admitted, _ = classify_balance_observations(
        resolved,
        frozenset(context.spec.selection.quality),
        (low, high),
        online=False,
        bracket_start=info.harvest is not None and info.window.kind == "event_span",
        logged=False,
        allow_left_censored=info.harvest is None,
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


def collect_observations(
    info: BalanceInputSnapshot,
    records: Iterable[RetainedObservation],
    writer: _ChunkWriter | None,
    quality: frozenset[str],
) -> tuple[BalanceInputSnapshot, list[Observation], set[UUID]]:
    """Keep selected observations and record their exclusions and source generations."""
    counts: Counter[ResolverReason] = Counter()
    observations: list[Observation] = []
    generations: set[UUID] = set()
    seen: set[int] = set()
    repeated: int | None = None
    count = 0
    for record in records:
        count += 1
        if writer is not None:
            writer.append(record)
        if record.exclusion:
            counts[record.exclusion] += 1
            continue
        observation = balance_observation(record)
        observations.append(observation)
        if record.assay_result_id is None and record.quality != "bad":
            coordinate = time_key(record.evaluation_time_hours.decode())
            if coordinate is not None:
                if coordinate in seen and (repeated is None or coordinate < repeated):
                    repeated = coordinate
                seen.add(coordinate)
                if (
                    record.input_key == "run.volume"
                    and record.ingestion_job_id is not None
                    and record.quality in quality
                    and observation.value is not None
                    and math.isfinite(observation.value)
                ):
                    generations.add(record.ingestion_job_id)
    return (
        info.model_copy(
            update={
                "selected_count": count,
                "resolver_exclusions": dict(counts),
                "reason": ReasonCode.REPEATED_TIME if repeated is not None else info.reason,
                "repeated_time_hours": repeated / MICROSECONDS_PER_HOUR
                if repeated is not None
                else None,
            }
        ),
        observations,
        generations,
    )
