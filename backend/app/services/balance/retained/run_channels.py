"""Resolve and replay the run-owned inputs of a retained balance."""

import json
import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import JsonValue, TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, ASCII_COMPACT_FINITE, canonical_bytes
from app.core.quantity_kinds import REPORTED_IVCD_ROOT
from app.kernel.refusals import Refusal
from app.models.domain import (
    Acquisition,
    MeasurementChannel,
    MeasurementType,
    SourceClockAlignment,
    Unit,
)
from app.schemas.balance_roles import (
    MetricIdentity,
    SpeciesIdentity,
    balance_role_problems,
    cell_biomass_role,
)
from app.schemas.balance_specs import ClosureCalculation, ScientificSpecV2, spec_inputs
from app.schemas.gas_specs import EXCHANGE_SPECIES, GasFromRunDeclaration, gas_inputs
from app.schemas.retained_balance import BalanceSnapshotContext, RunFactRefusal
from app.schemas.run_gas import GAS_SOURCE_INVALID, RunGasSourceDeclare
from app.schemas.run_solutions import SolutionNotBuilt
from app.schemas.run_volumes import DensityFromSeries, EvaporationFromSeries
from app.schemas.scientific_specs import SpecInput
from app.schemas.series import AcquisitionRead, NativeOrigin
from app.services.balance.evaluator import (
    REPORTED_IVCD_INPUT,
    RUN_FACT_ACQUISITION_AMBIGUOUS,
    RUN_FACT_ACQUISITION_NONE,
    BalanceResult,
    RunChannels,
    closure_entries,
    consumed_gas,
    effective_spec,
    evaluate_balance_run,
    gas_source_conflict,
    unused_closure_species,
)
from app.services.balance.kernel import Element
from app.services.balance.retained.definitions import balance_species_identities
from app.services.balance.retained.observations import balance_input
from app.services.balance.run_facts import RunFacts
from app.services.clock_alignment import alignment_evidence
from app.services.retained_channels import ChannelInputs
from app.services.retained_records import resolved_window_instance
from app.services.run_gas_sources import find_gas_source, validate_gas_source
from app.services.scientific_catalog import metric_identity
from app.services.scientific_methods import (
    Observation,
    ReasonCode,
    ResolvedInterval,
)
from app.services.unit_conversion import conversion_root

_FACTS = TypeAdapter(RunFacts)
_ORIGIN = TypeAdapter(NativeOrigin)
RunGasPolicy = Literal["unused", "optional", "required"]


def invalid_gas_fact(error: Refusal) -> RunFactRefusal:
    """Keep the gas route's refusal code and diagnostic on the balance result."""
    detail = error.detail
    if not isinstance(detail, dict) or detail.get("code") != GAS_SOURCE_INVALID:
        raise error
    return RunFactRefusal(reason=GAS_SOURCE_INVALID, role=str(detail["field"]), message=str(error))


def run_gas_policy(spec: ScientificSpecV2) -> RunGasPolicy:
    if isinstance(spec.calculation, ClosureCalculation) and not spec.calculation.uses_gas:
        return "unused"
    return "required" if isinstance(spec.gas, GasFromRunDeclaration) else "optional"


def balance_gas_source(
    db: Session, workspace_id: UUID, run_id: UUID, policy: RunGasPolicy
) -> tuple[RunGasSourceDeclare | None, RunFactRefusal | None]:
    """Read the scoped declaration and validate explicitly chosen run gas inputs."""
    if policy == "unused":
        return None, None
    try:
        source = find_gas_source(db, workspace_id, run_id)
        if source is not None and policy == "required":
            validate_gas_source(db, workspace_id, run_id, source.gas, reading=True)
    except Refusal as error:
        return None, invalid_gas_fact(error)
    return source, None


def freeze_run_facts(facts: RunFacts) -> dict[str, JsonValue]:
    """Encode detached run facts in a stable order for the snapshot digest."""
    document = _FACTS.dump_python(facts, mode="json")
    document["sample_hours"].sort()
    document["opening"]["substrates"].sort()
    for solution in document["solutions"]:
        solution["failed_species"].sort()
    return json.loads(canonical_bytes(document, ARTIFACT_V1))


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
    spec = effective_spec(spec, None)
    given: dict[str, SpecInput] = {}
    if spec.calculation.method == "viable_cell_integrals:v1":
        reported = db.scalar(select(MeasurementType).where(MeasurementType.code == "ivcd"))
        if (
            reported is not None
            and reported.default_unit_id is not None
            and conversion_root(db.get_one(Unit, reported.default_unit_id)).symbol
            == REPORTED_IVCD_ROOT
            and _has_channel(db, facts.opening.run_id, reported.id)
        ):
            given[REPORTED_IVCD_INPUT] = _measurement(reported.id)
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
        count_role = cell_biomass_role(spec)
        codes = {
            identities[item.metric_id].species
            for key, item in spec_inputs(spec).items()
            if item.metric_id in identities
            and (key != count_role or not identities[item.metric_id].cell_density)
        }
        if (
            isinstance(spec.calculation, ClosureCalculation)
            and all(item.metric_id in identities for item in spec_inputs(spec).values())
            and not balance_role_problems(spec, identities, species)
        ):
            entries = closure_entries(spec, identities, species)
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
            gas = consumed_gas(source.gas)
        if (spec.gas is None or isinstance(spec.gas, GasFromRunDeclaration)) and gas is not None:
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


def replay_balance(
    context: BalanceSnapshotContext, observations: Mapping[str, list[Observation]]
) -> BalanceResult:
    """Decode the frozen balance inputs for evaluation at preparation or replay."""
    facts = _FACTS.validate_json(canonical_bytes(context.run_facts, ASCII_COMPACT_FINITE))

    def volume_window() -> ResolvedInterval | None:
        volume = context.inputs.get("run.volume")
        window = resolved_window_instance(volume.window) if volume is not None else None
        return window if isinstance(window, ResolvedInterval) else None

    concentration = context.inputs.get("concentration")
    harvest = (
        resolved_window_instance(concentration.harvest)
        if concentration is not None and concentration.harvest is not None
        else None
    )
    assert not isinstance(harvest, ResolvedInterval)
    return evaluate_balance_run(
        context.spec,
        context.run_id,
        context.metric_identities,
        context.species_identities,
        facts=facts,
        run=RunChannels(
            metric_ids={
                key: metric_id
                for key, metric_id in context.run_fact_inputs.items()
                if key != REPORTED_IVCD_INPUT or key in context.inputs
            },
            reasons={
                key: (info.reason, info.repeated_time_hours)
                for key, info in context.inputs.items()
                if info.reason is not None
            },
            volume_window=volume_window,
            gas_source=context.run_gas_source,
            refusal=context.run_fact_refusal,
            read=lambda key: balance_input(context, key, observations[key]),
            harvest=harvest,
        ),
    )
