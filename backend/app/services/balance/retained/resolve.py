"""Prepare version 2 manifests from a balance specification's named inputs."""

from __future__ import annotations

import platform
from collections.abc import Callable, Collection
from dataclasses import replace
from pathlib import Path
from typing import cast
from uuid import UUID

from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import Run
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.balance_roles import cell_biomass_role
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.response_templates import HARVEST_TITER
from app.schemas.retained_balance import (
    BalanceInputSnapshot,
    BalanceResponsePreview,
    BalanceSnapshotContext,
    RetainedBalanceAccounting,
    RunFactRefusal,
)
from app.schemas.retained_inputs import (
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedSourceReference,
    ScalarSourceEvidence,
)
from app.schemas.run_gas import GAS_SOURCE_MISSING
from app.schemas.series import CollectionOrigin
from app.services import retained_records
from app.services.analysis_conventions import current_analysis_convention
from app.services.analysis_plans import current_analysis_plan
from app.services.balance.evaluator import (
    BALANCE_METHODS,
    REPORTED_IVCD_INPUT,
    RUN_FACT_METRIC_UNAPPROVED,
    BalanceResult,
    effective_spec,
    gas_source_conflict,
    retain_balance_result,
)
from app.services.balance.retained.observations import (
    balance_advisory,
    balance_basis,
    collect_observations,
    snapshot_repeats,
)
from app.services.balance.retained.run_channels import (
    balance_gas_source,
    balance_identities,
    freeze_run_facts,
    invalid_gas_fact,
    replay_balance,
    run_fact_acquisition_refusal,
    run_fact_channels,
    run_gas_policy,
)
from app.services.balance.run_facts import read_run_facts, volume_sample_order
from app.services.clock_alignment import alignment_evidence, source_alignment
from app.services.experiments import visible_experiment
from app.services.response_input_digests import (
    ResponseCatalogue,
    ResponseInputDigests,
    balance_approval_digest,
)
from app.services.retained_assays import AssayInputs
from app.services.retained_catalogue import MAX_CONTEXT_BYTES, load_catalogue, retained_units
from app.services.retained_channels import ChannelInputs
from app.services.retained_execution import (
    CHUNKED_OBSERVATIONS,
    PREVIEW_ROW_LIMIT,
)
from app.services.retained_input_files import RetainedFile
from app.services.retained_publication import _ChunkWriter
from app.services.retained_reservation import retained_bytes
from app.services.retained_snapshot import (
    RecordContext,
    RetainedInputView,
    output_reason,
    resolve_window,
    select_acquisition,
)
from app.services.retained_storage import RetainedStorageError
from app.services.run_gas_sources import invalid_gas_acquisition
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_methods import version_digest
from app.services.scientific_outcomes import ReasonCode

BALANCE_RESOLVER_VERSION = 8


def balance_resolver_digest() -> str:
    """Return the current balance input resolver identity."""
    return version_digest("balance_resolver", BALANCE_RESOLVER_VERSION)


def stream_balance(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV2,
    plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    checkpoint: Callable[[], None],
    *,
    experiment_id: UUID | None,
    writer: _ChunkWriter | None = None,
    version_id: UUID | None = None,
) -> tuple[
    BalanceSnapshotContext,
    BalanceResult,
    tuple[ScalarSourceEvidence, ...],
    tuple[RetainedSourceReference, ...],
    tuple[RetainedFile, ...],
    ResponseInputDigests | None,
]:
    """Resolve and evaluate a balance while streaming its retained evidence."""
    run_query = select(
        Run.id, Run.data_revision, Run.origin_ts_utc, Run.origin_kind, Run.operation_mode
    ).where(Run.id == run_id, Run.workspace_id == workspace_id)
    run = db.execute(run_query).one_or_none()
    if run is None:
        raise workspace_not_found()
    metrics, units, report, fingerprint, plan, epoch = load_catalogue(db, plan)
    approvals = {entry.metric_id: entry for entry in plan.metrics}
    metric_facts = {entry["id"]: entry for entry in report["definitions"]["measurement_types"]}
    fingerprints = unit_evidence_fingerprints(db)
    pin = (
        current_analysis_plan(db, visible_experiment(db, workspace_id, experiment_id))
        if experiment_id is not None
        else None
    )
    convention = (
        db.get_one(AnalysisConventionVersion, pin.convention_version_id)
        if pin is not None
        else current_analysis_convention(db)
    )
    facts = read_run_facts(db, run_id)
    gas_policy = run_gas_policy(spec)
    gas, fact_refusal = balance_gas_source(db, workspace_id, run_id, gas_policy)
    if gas_policy == "required" and gas is None and fact_refusal is None:
        name = db.scalar(select(Run.name).where(Run.id == run_id, Run.workspace_id == workspace_id))
        fact_refusal = RunFactRefusal(
            reason=GAS_SOURCE_MISSING,
            role="run.gas_source",
            message=f'Run "{name}" is missing a gas source declaration.',
        )
    identities, species = balance_identities(db, effective_spec(spec, gas), metrics, gas)
    fact_inputs = run_fact_channels(db, spec, facts, gas, identities, species)
    fact_refusal = fact_refusal or gas_source_conflict(spec, gas)
    context = BalanceSnapshotContext(
        workspace_id=workspace_id,
        run_id=run_id,
        run_revision=str(run.data_revision),
        run_origin_ts_utc=run.origin_ts_utc,
        run_origin_kind=run.origin_kind,
        catalogue_fingerprint=fingerprint,
        catalogue_epoch=epoch,
        spec=spec,
        spec_version_id=version_id,
        units=retained_units(units),
        inputs={},
        run_facts={},
        run_gas_source=gas,
        run_fact_inputs={key: given.metric_id for key, given in fact_inputs.items()},
        run_fact_refusal=None,
        metric_identities=identities,
        species_identities=species,
        convention_version=convention.version,
        convention_digest=convention.document_digest,
        convention=AnalysisConventionsV1.model_validate(convention.document),
        selected_count=0,
        runtime_python=platform.python_version(),
        runtime_implementation=platform.python_implementation(),
        resolver_implementation_digest=balance_resolver_digest(),
    )
    balance_advisory(context)
    definition = BALANCE_METHODS[spec.calculation.method]
    opening_hours = facts.opening.inoculation_hours if definition.opens_at_inoculation else None
    limit = CHUNKED_OBSERVATIONS if writer else PREVIEW_ROW_LIMIT
    pending = {}
    all_sources = set()
    varying = 0
    selected_count = 0
    count_role = cell_biomass_role(spec)
    for key, given in (spec_inputs(spec) | fact_inputs).items():
        checkpoint()
        approval = approvals.get(given.metric_id)
        if approval is None:
            if key == REPORTED_IVCD_INPUT:
                continue
            if key in fact_inputs:
                fact_refusal = fact_refusal or RunFactRefusal(
                    reason=RUN_FACT_METRIC_UNAPPROVED, role=key
                )
                continue
            raise RetainedStorageError("retained_metric_unapproved")
        metric = metrics[given.metric_id]
        basis, factor = balance_basis(
            db, metric, approval, units, cell_basis=key in (count_role, REPORTED_IVCD_INPUT)
        )
        allow_censored = (
            definition.censored_role is not None
            and definition.censored_role(spec, facts.opening, {key: metric.species}) == key
        )
        view = RetainedInputView(
            key,
            given,
            spec.selection,
            basis,
            factor,
            allow_censored,
            review_product_limits=key == "formed_concentration"
            or (key == "concentration" and spec.calculation.method == "volumetric_productivity:v1"),
        )
        reader = (
            ChannelInputs(db, workspace_id, run_id, metric, fingerprints)
            if given.source_kind == "measurements"
            else AssayInputs(db, workspace_id, run_id, view, fingerprints)
        )
        count, size = reader.retained_size()
        selected_count += count
        if selected_count > limit:
            raise RetainedStorageError(
                "retained_chunk_limit" if writer else "retained_observation_limit"
            )
        varying += size + count * len(key.encode())
        sources = reader.source_ids(1025)
        all_sources.update(sources)
        if len(all_sources) > 1024:
            raise RetainedStorageError("retained_source_limit")
        pending[key] = view, reader, sources, approval, metric

    scopes = [
        scope
        for _, reader, sources, _, _ in pending.values()
        for scope in retained_records._provenance_scopes(reader, workspace_id, run_id, sources)
    ]
    source_ids = sorted(all_sources)
    if writer is not None:
        writer.reserve(
            retained_bytes(db, (selected_count, varying), workspace_id, run_id, source_ids, scopes)
        )
    references, proofs, evidence, unavailable = [], [], [], set()
    for source in retained_records._verified_sources(
        db, source_ids, workspace_id, run_id, storage_root=storage_root, checkpoint=checkpoint
    ):
        if not source.available:
            unavailable.add(source.data_source_id)
        ordinal = (
            writer.append(
                RetainedProvenance(
                    category="source", identity=source.data_source_id, facts=source.facts
                )
            )
            if writer
            else None
        )
        for role, original, proof in source.artifacts:
            entry = ScalarSourceEvidence(
                data_source_id=source.data_source_id,
                uploaded_file_id=cast(UUID, source.uploaded_file_id),
                role=role,
                sha256=proof.sha256,
                byte_length=proof.byte_length,
            )
            evidence.append(entry)
            if ordinal is not None:
                references.append(
                    RetainedSourceReference(
                        **dict(entry),
                        original_storage_key=original,
                        storage_key=proof.storage_key,
                        provenance_chunk_ordinal=ordinal,
                    )
                )
                proofs.append(proof)
    retained_records._provenance(db, scopes, writer, checkpoint)
    acquisitions = {}
    for key, (view, reader, _, approval, _) in pending.items():
        reader.exclude(approval, unavailable)
        acquisitions[key] = select_acquisition(
            db, workspace_id, run_id, view, *reader.eligible_acquisitions()
        )
        if key in fact_inputs and key != REPORTED_IVCD_INPUT and fact_refusal is None:
            assert isinstance(reader, ChannelInputs)
            fact_refusal = run_fact_acquisition_refusal(
                db, run_id, key, reader, acquisitions[key], run.origin_ts_utc, run.origin_kind
            )
            if gas_policy == "required" and key.startswith("gas.") and fact_refusal is not None:
                fact_refusal = invalid_gas_fact(invalid_gas_acquisition(key))
    frames = {key: acq.native_origin for key, (acq, _, _) in acquisitions.items() if acq}
    run_clock = bool(
        facts.sample_hours
        or facts.opening.inoculation_hours is not None
        or any(solution.declared_additions for solution in facts.solutions)
    )
    alignments = {
        key: source_alignment(db, run_id, frame.data_source_id)
        for key, frame in frames.items()
        if frame.kind == "source_relative"
    }

    def incompatible(key: str, roles: Collection[str]) -> bool:
        frame = frames[key]
        if frame.kind != "source_relative":
            return frame.kind == "absolute_utc" and run.origin_ts_utc is None
        if not (key in fact_inputs and run_clock) and all(
            frames[role] == frame or pending[role][2] == [frame.data_source_id] for role in roles
        ):
            return False
        physical = any(frames[role].kind != "source_relative" for role in roles)
        return alignments[key] is None or (
            (physical or run_clock) and run.origin_kind != "declared"
        )

    required = frames.keys() - {REPORTED_IVCD_INPUT}
    mismatched = {key for key in required if incompatible(key, required)}
    # A required input off the reported IVCD's clock withholds the comparison, not the result.
    if REPORTED_IVCD_INPUT in frames and any(incompatible(key, frames) for key in frames):
        mismatched.add(REPORTED_IVCD_INPUT)
    observations = {}
    quality = frozenset(spec.selection.quality)
    for key, (view, reader, _, approval, metric) in pending.items():
        acquisition, acq_reason, eligible = acquisitions[key]
        frame = acquisition.native_origin if acquisition else None
        alignment = alignments.get(key)
        window_acquisition = acquisition
        if acquisition is not None and frame is not None and frame.kind == "manual_entry":
            window_acquisition = acquisition.model_copy(
                update={
                    "native_origin": CollectionOrigin(kind="sample_collection", schema_version=1)
                }
            )
        window = resolve_window(db, run, window_acquisition, spec.selection.window)
        harvest = (
            resolve_window(db, run, window_acquisition, HARVEST_TITER.window)
            if spec.calculation.method == "volumetric_productivity:v1" and key == "concentration"
            else None
        )
        unit_reason = output_reason(view, approval, units, metric=metric)
        reason = (
            acq_reason
            or unit_reason
            or window.reason
            or (ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE if key in mismatched else None)
        )
        info = BalanceInputSnapshot(
            plan=RetainedPlanIdentity(
                schema_version=2,
                plan_digest=report["plan_digest"],
                catalogue_digest=report["catalogue_digest"],
                reviewer=plan.reviewer,
                reviewed_at=plan.reviewed_at,
                consumed_approval=approval,
            ),
            metric=to_jsonable_python(metric_facts[metric.id]),
            basis_unit_id=cast(UUID, view.basis.unit_id),
            conversion_factor=str(view.root_factor) if view.root_factor is not None else None,
            acquisition=acquisition,
            acquisition_reason=acq_reason,
            eligible_acquisition_count=eligible,
            output_unit_reason=unit_reason,
            window=window,
            harvest=harvest,
            selected_count=0,
            resolver_exclusions={},
            clock_alignment=alignment_evidence(alignment) if alignment is not None else None,
            reason=reason,
        )
        records = reader.records(
            RecordContext(acquisition, reason is not None, view, units, run, checkpoint)
        )
        info, observations[key], generations = collect_observations(info, records, writer, quality)
        context.inputs[key] = info
        if isinstance(reader, AssayInputs):
            context.inputs[key] = snapshot_repeats(context, key, observations[key], opening_hours)
        elif key == "run.volume":
            order, profiles = volume_sample_order(db, generations)
            facts = replace(facts, sample_order=order, sample_order_profiles=profiles)
    if sum(info.selected_count for info in context.inputs.values()) != selected_count:
        raise RetainedStorageError("retained_accounting_mismatch")
    context = context.model_copy(
        update={
            "selected_count": selected_count,
            "run_facts": freeze_run_facts(facts),
            "run_fact_refusal": fact_refusal,
        }
    )
    result = replay_balance(context, observations)
    for key in context.run_fact_inputs.keys() & result.accounting.keys():
        accounting = RetainedBalanceAccounting.model_validate(
            result.accounting[key], from_attributes=True
        )
        context.inputs[key] = context.inputs[key].model_copy(update={"accounting": accounting})
    encoded = canonical_bytes(context.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    if len(encoded) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    checkpoint()
    digests = None
    if writer is not None:
        digests = ResponseInputDigests(
            ResponseCatalogue.load(db).balance_digest(
                {given.metric_id for given in (spec_inputs(spec) | fact_inputs).values()},
                {key: item[3] for key, item in pending.items()},
                facts,
                set(species),
                spec.calculation.method,
            ),
            balance_approval_digest({key: item[3] for key, item in pending.items()}),
        )
    return context, result, tuple(evidence), tuple(references), tuple(proofs), digests


def preview_balance(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV2,
    *,
    experiment_id: UUID | None,
    catalogue_plan: UUID,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> BalanceResponsePreview:
    """Resolve and evaluate an unsaved spec without publishing evidence."""
    context, result, evidence, _, _, _ = stream_balance(
        db,
        workspace_id,
        run_id,
        spec,
        catalogue_plan,
        storage_root,
        checkpoint,
        experiment_id=experiment_id,
    )
    return BalanceResponsePreview(
        snapshot=context,
        sources=evidence,
        result=retain_balance_result(result),
    )
