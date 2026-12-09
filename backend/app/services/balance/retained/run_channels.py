"""Resolve and replay the run-owned inputs of a retained balance."""

import json
import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue, TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import Acquisition, MeasurementChannel, MeasurementType, SourceClockAlignment
from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity, balance_role_problems
from app.schemas.balance_specs import ClosureCalculation, ScientificSpecV2, spec_inputs
from app.schemas.gas_specs import EXCHANGE_SPECIES, CompositionGas, gas_inputs
from app.schemas.retained_balance import BalanceSnapshotContext, RunFactRefusal
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.run_solutions import SolutionNotBuilt
from app.schemas.run_volumes import DensityFromSeries, EvaporationFromSeries
from app.schemas.scientific_specs import SpecInput
from app.schemas.series import AcquisitionRead, NativeOrigin
from app.services.balance.evaluator.admission import classify_balance_observations
from app.services.balance.evaluator.closure import (
    _entries,
    evaluate_closure,
    unused_closure_species,
)
from app.services.balance.evaluator.gas import gas_totals, unused_gas_inputs
from app.services.balance.evaluator.mass import evaluate_mass_closure
from app.services.balance.evaluator.methods import (
    BALANCE_METHODS,
    evaluate_balance,
    method_implementation_digest,
)
from app.services.balance.evaluator.results import BalanceInputAccounting, BalanceResult, refused
from app.services.balance.kernel.elements import Element
from app.services.balance.kernel.record import Series
from app.services.balance.kernel.refusals import Refusal, RefusalReason
from app.services.balance.retained.definitions import balance_species_identities
from app.services.balance.retained.observations import balance_input
from app.services.balance.run_facts.facts import RunFacts
from app.services.clock_alignment import alignment_evidence
from app.services.retained_channels import ChannelInputs
from app.services.retained_records import resolved_window_instance
from app.services.scientific_catalog import metric_identity
from app.services.scientific_methods import (
    REASON_OUTCOME,
    Observation,
    Outcome,
    ReasonCode,
    ResolvedInterval,
)

RUN_FACT_METRIC_UNAPPROVED = "run_fact_metric_unapproved"
RUN_FACT_ACQUISITION_NONE = "run_fact_acquisition_none"
RUN_FACT_ACQUISITION_AMBIGUOUS = "run_fact_acquisition_ambiguous"
RUN_FACT_GAS_CONFLICT = "run_fact_gas_conflict"
_FACTS = TypeAdapter(RunFacts)
_ORIGIN = TypeAdapter(NativeOrigin)


def freeze_run_facts(facts: RunFacts) -> dict[str, JsonValue]:
    """Encode detached run facts in a stable order for the snapshot digest."""
    document = _FACTS.dump_python(facts, mode="json")
    document["sample_hours"].sort()
    document["opening"]["substrates"].sort()
    for solution in document["solutions"]:
        solution["failed_species"].sort()
    return json.loads(canonical_bytes(document, ARTIFACT_V1))


def _closure_reads_gas(spec: ScientificSpecV2) -> bool:
    calculation = spec.calculation
    return calculation.method == "mass_closure:v1" or (
        isinstance(calculation, ClosureCalculation) and calculation.parameters.element != "nitrogen"
    )


def gas_source_conflict(
    spec: ScientificSpecV2, source: RunGasSourceDeclare | None
) -> RunFactRefusal | None:
    """Name the conflicting declarations when the spec and run supply gas evidence."""
    if source is None or not _closure_reads_gas(spec):
        return None
    given = [f"spec.inputs.{key}" for key in EXCHANGE_SPECIES if key in spec.inputs]
    if spec.gas is not None:
        given.append("spec.gas")
    if spec.absent_gases:
        given.append("spec.absent_gases")
    if not given:
        return None
    return RunFactRefusal(
        reason=RUN_FACT_GAS_CONFLICT, role="run.gas_source", sources=(*given, "run.gas_source")
    )


def effective_spec(spec: ScientificSpecV2, source: RunGasSourceDeclare | None) -> ScientificSpecV2:
    """Supply a closure's undeclared gas form from the retained run declaration."""
    if (
        source is not None
        and _closure_reads_gas(spec)
        and gas_source_conflict(spec, source) is None
    ):
        return spec.model_copy(update={"gas": _consumed_gas(source.gas)})
    return spec


def _consumed_gas(gas: CompositionGas) -> CompositionGas:
    unused = unused_gas_inputs(gas)
    lines = {
        name: line.model_copy(
            update={
                field: None for field in ("inert", "water") if f"gas.lines.{name}.{field}" in unused
            }
        )
        for name, line in gas.lines.items()
    }
    outlet = gas.outlet.model_copy(
        update={field: None for field in ("inert", "water") if f"gas.outlet.{field}" in unused}
    )
    return gas.model_copy(update={"lines": lines, "outlet": outlet})


def balance_identities(
    db: Session,
    spec: ScientificSpecV2,
    metrics: Mapping[UUID, MeasurementType],
    source: RunGasSourceDeclare | None,
) -> tuple[dict[UUID, MetricIdentity], dict[str, SpeciesIdentity]]:
    """Freeze the physical roles and species formulas the evaluator reads."""
    ids = {given.metric_id for given in spec_inputs(spec).values()}
    if source is not None:
        ids.update(item.spec_input.metric_id for item in gas_inputs(source.gas).values())
    identities = {mid: metric_identity(db, metrics[mid]) for mid in ids if mid in metrics}
    codes = {metric.species for metric in identities.values() if metric.species is not None}
    if spec.gas is not None and isinstance(spec.calculation, ClosureCalculation):
        codes.update(EXCHANGE_SPECIES.values())
    species = balance_species_identities(db, codes)
    return identities, {
        code: SpeciesIdentity(
            replace(
                formula, elements={key: float(value) for key, value in formula.elements.items()}
            )
            if formula is not None
            else None,
            used,
        )
        for code, (formula, used) in species.items()
    }


def run_fact_channels(
    db: Session,
    spec: ScientificSpecV2,
    facts: RunFacts,
    source: RunGasSourceDeclare | None,
    identities: Mapping[UUID, MetricIdentity],
    species: Mapping[str, SpeciesIdentity],
) -> dict[str, SpecInput]:
    """Name the declared run channels read alongside the authored inputs."""
    given: dict[str, SpecInput] = {}
    volume = facts.volume
    mass = spec.calculation.method == "mass_closure:v1"
    if volume is not None:
        given["run.volume"] = _measurement(volume.metric_id)
        if (
            volume.source in ("weight_over_density", "reconstructed")
            or (mass and volume.source == "measured")
        ) and isinstance(volume.density, DensityFromSeries):
            given["run.density"] = _measurement(volume.density.metric_id)
        if (mass or volume.gas_and_evaporation == "not_counted") and isinstance(
            volume.evaporation, EvaporationFromSeries
        ):
            given["run.evaporation"] = _measurement(volume.evaporation.metric_id)
        if not mass and volume.gas_and_evaporation == "not_counted":
            implicit = facts.broth_density_metric_id
            if implicit is not None and _has_channel(db, facts.opening.run_id, implicit):
                density = _measurement(implicit)
                if "run.density" not in given:
                    given["run.density"] = density
                elif given["run.density"] != density:
                    given["run.broth_density"] = density
    if mass:
        for solution in facts.solutions:
            if (metric_id := solution.declaration.channel_metric_id) is not None:
                given[f"solutions.{solution.declaration.name}"] = _measurement(metric_id)
    else:
        codes = {
            identities[item.metric_id].species
            for item in spec_inputs(spec).values()
            if item.metric_id in identities
        }
        if (
            isinstance(spec.calculation, ClosureCalculation)
            and all(item.metric_id in identities for item in spec_inputs(spec).values())
            and not balance_role_problems(spec, identities, species)
        ):
            entries = _entries(spec, identities, species)
            codes = entries.keys() - unused_closure_species(
                entries, Element(spec.calculation.parameters.element)
            )
        for solution in facts.solutions:
            metric_id = solution.declaration.channel_metric_id
            if (
                metric_id is not None
                and not isinstance(solution.strengths, SolutionNotBuilt)
                and (not solution.delivered_species or solution.delivered_species & codes)
            ):
                given[f"solutions.{solution.declaration.name}"] = _measurement(metric_id)
    if source is not None and gas_source_conflict(spec, source) is None:
        gas = effective_spec(spec, source).gas
        if spec.calculation.method not in ("closure:v1", "mass_closure:v1") and (
            volume is not None and volume.gas_and_evaporation == "not_counted"
        ):
            gas = _consumed_gas(source.gas)
        if spec.gas is None and gas is not None:
            given.update({key: item.spec_input for key, item in gas_inputs(gas).items()})
    return given


def _measurement(metric_id: UUID) -> SpecInput:
    return SpecInput(metric_id=metric_id, source_kind="measurements")


def _has_channel(db: Session, run_id: UUID, metric_id: UUID) -> bool:
    return bool(
        db.scalar(
            select(
                select(MeasurementChannel.id)
                .where(
                    MeasurementChannel.run_id == run_id,
                    MeasurementChannel.measurement_type_id == metric_id,
                )
                .exists()
            )
        )
    )


def run_fact_acquisition_refusal(
    db: Session,
    run_id: UUID,
    key: str,
    reader: ChannelInputs,
    selection: tuple[AcquisitionRead | None, ReasonCode | None, int],
    origin: datetime | None,
    origin_kind: str | None,
) -> RunFactRefusal | None:
    """Locate ambiguous or absent acquisition evidence for a run channel."""
    selected, reason, _ = selection
    eligible = reader.eligible_ids()
    if reason is not ReasonCode.ACQUISITION_AMBIGUOUS:
        if selected is None or selected.id not in eligible:
            return RunFactRefusal(reason=RUN_FACT_ACQUISITION_NONE, role=key)
        return None
    frames = {
        identity: _ORIGIN.validate_python(frame)
        for identity, frame in db.execute(
            select(Acquisition.id, Acquisition.native_origin).where(Acquisition.id.in_(eligible))
        )
    }
    relative = {
        identity: frame.data_source_id
        for identity, frame in frames.items()
        if frame.kind == "source_relative"
    }
    alignments = {
        row.data_source_id: alignment_evidence(row)
        for row in db.scalars(
            select(SourceClockAlignment).where(
                SourceClockAlignment.run_id == run_id,
                SourceClockAlignment.data_source_id.in_(set(relative.values())),
            )
        )
    }
    absolute = frames.keys() - relative.keys()
    clocks = defaultdict(list)
    for identity, span in reader.eligible_spans(origin, absolute).items():
        source = relative.get(identity)
        if source is not None and source in alignments and origin_kind == "declared":
            source = None
        clocks[source].append(span)
    time = min(
        (overlap for spans in clocks.values() if (overlap := _first_overlap(spans)) is not None),
        default=None,
    )
    return RunFactRefusal(
        reason=RUN_FACT_ACQUISITION_AMBIGUOUS,
        role=key,
        time_hours=time,
        clock_alignments=alignments,
    )


def _first_overlap(spans: list[tuple[float, float]]) -> float | None:
    high = -math.inf
    for start, end in sorted(spans):
        if start <= high:
            return start
        high = end
    return None


def evaluate_retained_balance(
    context: BalanceSnapshotContext, observations: Mapping[str, list[Observation]]
) -> BalanceResult:
    """Evaluate the same detached facts and records at preparation and replay."""
    facts = _FACTS.validate_json(canonical_bytes(context.run_facts, ASCII_COMPACT_FINITE))
    facts.check_run(context.run_id)
    spec = effective_spec(context.spec, context.run_gas_source)
    method = spec.calculation.method
    run_accounting: dict[str, BalanceInputAccounting] = {}
    base = BalanceResult(
        context.run_id,
        method,
        Outcome.MISSING,
        run_accounting,
        operation_mode=facts.operation_mode,
        evaluator_version=BALANCE_METHODS[method].version,
        implementation_digest=method_implementation_digest(method),
    )
    if refusal := context.run_fact_refusal:
        if (
            method == "mass_closure:v1"
            and refusal.role == "run.volume"
            and refusal.reason == RUN_FACT_ACQUISITION_NONE
        ):
            return refused(base, Refusal(RefusalReason.NO_VOLUME_CHANNEL), refusal.role)
        outcome = {
            RUN_FACT_ACQUISITION_NONE: Outcome.MISSING,
            RUN_FACT_ACQUISITION_AMBIGUOUS: Outcome.AMBIGUOUS,
        }.get(refusal.reason, Outcome.INCOMPATIBLE)
        return replace(
            base,
            outcome=outcome,
            reason=refusal.reason,
            role=refusal.role,
            time_hours=refusal.time_hours,
            sources=refusal.sources,
        )
    identities, species = context.metric_identities, context.species_identities
    if problems := balance_role_problems(spec, identities, species):
        return refused(base, Refusal("balance_role_invalid"), next(iter(problems)))
    quality = frozenset(spec.selection.quality)
    channels: dict[UUID, Series] = {}
    gas_series: dict[str, Series] = {}
    needed = spec_inputs(spec)
    for key, metric_id in sorted(context.run_fact_inputs.items()):
        info = context.inputs[key]
        if key.startswith("gas.") and key in needed and info.reason is None:
            continue
        if info.reason is not None:
            return replace(
                base,
                outcome=REASON_OUTCOME[info.reason],
                reason=info.reason,
                role=key,
                time_hours=info.repeated_time_hours,
            )
        accounting, readings, _ = classify_balance_observations(
            balance_input(context, key, observations[key]),
            quality,
            (-math.inf, math.inf),
            online=False,
            logged=False,
            allow_left_censored=False,
        )
        run_accounting[key] = accounting
        if accounting.non_finite:
            reason = ReasonCode.NON_FINITE_VALUE
            return replace(base, outcome=REASON_OUTCOME[reason], reason=reason, role=key)
        series = Series.from_points((time, value) for time, value, _ in readings)
        if key.startswith("gas."):
            gas_series[key] = series
        else:
            channels[metric_id] = series
    inputs = {key: balance_input(context, key, observations[key]) for key in needed}
    gas = None
    if gas_series:
        source = context.run_gas_source
        assert source is not None
        gas = gas_totals(
            _consumed_gas(source.gas),
            gas_series,
            identities,
            max_bracket_gap_hours=spec.calculation.parameters.max_bracket_gap_hours,
        )
        if isinstance(gas, Refusal):
            return refused(base, gas, "run.gas_source")
    if spec.calculation.method == "closure:v1":
        result = evaluate_closure(spec, inputs, identities, species, facts=facts, channels=channels)
    elif spec.calculation.method == "mass_closure:v1":
        volume = context.inputs.get("run.volume")
        window = resolved_window_instance(volume.window) if volume is not None else None
        result = evaluate_mass_closure(
            spec,
            inputs,
            identities,
            facts=facts,
            channels=channels,
            run_window=window if isinstance(window, ResolvedInterval) else None,
        )
    else:
        result = evaluate_balance(
            spec,
            {key: inputs[key] for key in spec.inputs},
            identities,
            facts=facts,
            channels=channels,
            gas_totals=gas,
        )
    return replace(
        result,
        accounting={**result.accounting, **run_accounting},
        evaluator_version=base.evaluator_version,
        implementation_digest=base.implementation_digest,
    )
