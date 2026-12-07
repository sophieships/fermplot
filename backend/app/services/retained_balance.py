"""Prepare version 2 manifests from a balance specification's named inputs."""

from __future__ import annotations

import platform
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import cast
from uuid import UUID, uuid4

from pydantic_core import to_jsonable_python
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    assert_live_response_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import (
    ExperimentResponseSpecMetric,
    ExperimentResponseSpecVersion,
    Run,
    ScientificManifestAcquisition,
)
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.auth import Principal
from app.schemas.balance_specs import ScientificSpecV2, SpecificRateCalculation, spec_inputs
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.retained_balance import (
    BalanceInputSnapshot,
    BalanceManifestContext,
    BalanceResponsePreview,
    BalanceSnapshotContext,
    RetainedBalanceAccounting,
    RunFactRefusal,
)
from app.schemas.retained_inputs import (
    RetainedChunkReference,
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedSourceReference,
    ScalarSourceEvidence,
)
from app.schemas.series import CollectionOrigin
from app.services import retained_records
from app.services.analysis_conventions import current_analysis_convention
from app.services.analysis_plans import current_analysis_plan
from app.services.clock_alignment import alignment_evidence, source_alignment
from app.services.experiments import visible_experiment
from app.services.retained_assays import AssayInputs
from app.services.retained_balance_observations import (
    _collect,
    _repeats,
    balance_advisory,
    balance_basis,
)
from app.services.retained_catalogue import MAX_CONTEXT_BYTES, load_catalogue, retained_units
from app.services.retained_channels import ChannelInputs
from app.services.retained_execution import (
    CHUNKED_OBSERVATIONS,
    PREVIEW_ROW_LIMIT,
    RETAINED_BUDGET,
    _scientific_snapshot,
)
from app.services.retained_input_files import RetainedFile
from app.services.retained_publication import PreparationGuard, _ChunkWriter, _root_digest
from app.services.retained_reservation import ScalarReservation, retained_bytes
from app.services.retained_run_facts import (
    RUN_FACT_METRIC_UNAPPROVED,
    balance_identities,
    effective_spec,
    evaluate_retained_balance,
    freeze_run_facts,
    gas_source_conflict,
    run_fact_acquisition_refusal,
    run_fact_channels,
)
from app.services.retained_snapshot import (
    RecordContext,
    RetainedInputView,
    output_reason,
    resolve_window,
    select_acquisition,
)
from app.services.retained_storage import RetainedStorageError, storage_transaction
from app.services.run_balance_inputs import read_run_facts, volume_sample_order
from app.services.run_gas_sources import find_gas_source
from app.services.scientific_balance_results import BalanceResult
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_methods import version_digest
from app.services.scientific_outcomes import ReasonCode

__all__ = ["prepare_retained_balance", "preview_balance"]

BALANCE_RESOLVER_VERSION = 1
BALANCE_RESOLVER_IMPLEMENTATION_DIGEST = version_digest(
    "balance_resolver", BALANCE_RESOLVER_VERSION
)


@dataclass(frozen=True, slots=True)
class PreparedBalanceManifest:
    """A frozen manifest and its verified files, ready for an atomic publication."""

    manifest_id: UUID
    context: BalanceManifestContext
    chunks: tuple[RetainedChunkReference, ...]
    sources: tuple[RetainedSourceReference, ...]
    file_proofs: tuple[RetainedFile, ...]
    root_sha256: str
    acquisitions: tuple[ScientificManifestAcquisition, ...]
    result: BalanceResult


def _pinned_spec(
    db: Session, workspace_id: UUID, version_id: UUID
) -> tuple[ScientificSpecV2, UUID]:
    version = db.scalar(
        select(ExperimentResponseSpecVersion).where(
            ExperimentResponseSpecVersion.id == version_id,
            ExperimentResponseSpecVersion.workspace_id == workspace_id,
        )
    )
    if version is None:
        raise workspace_not_found()
    spec = ScientificSpecV2.model_validate(version.spec)
    pin = ExperimentResponseSpecMetric
    pins = select(pin.input_key, pin.metric_id).where(
        pin.spec_version_id == version_id, pin.workspace_id == workspace_id
    )
    pinned = dict(db.execute(pins).tuples().all())
    if pinned != {key: given.metric_id for key, given in spec_inputs(spec).items()}:
        raise RetainedStorageError("retained_balance_metric_pins")
    return spec, version.experiment_id


def _stream(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV2,
    plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    checkpoint: Callable[[], None],
    *,
    experiment_id: UUID,
    writer: _ChunkWriter | None = None,
    version_id: UUID | None = None,
) -> tuple[
    BalanceSnapshotContext,
    BalanceResult,
    tuple[ScalarSourceEvidence, ...],
    tuple[RetainedSourceReference, ...],
    tuple[RetainedFile, ...],
]:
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
    experiment = visible_experiment(db, workspace_id, experiment_id)
    pin = current_analysis_plan(db, experiment)
    convention = (
        db.get_one(AnalysisConventionVersion, pin.convention_version_id)
        if pin
        else current_analysis_convention(db)
    )
    facts = read_run_facts(db, run_id)
    gas = find_gas_source(db, workspace_id, run_id)
    identities, species = balance_identities(db, effective_spec(spec, gas), metrics, gas)
    fact_inputs = run_fact_channels(db, spec, facts, gas, identities, species)
    fact_refusal = gas_source_conflict(spec, gas)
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
        resolver_implementation_digest=BALANCE_RESOLVER_IMPLEMENTATION_DIGEST,
    )
    balance_advisory(context)
    opening = facts.opening if spec.calculation.method == "net_formation:v1" else None
    limit = CHUNKED_OBSERVATIONS if writer else PREVIEW_ROW_LIMIT
    pending = {}
    all_sources = set()
    varying = 0
    selected_count = 0
    for key, given in (spec_inputs(spec) | fact_inputs).items():
        checkpoint()
        approval = approvals.get(given.metric_id)
        if approval is None:
            if key in fact_inputs:
                fact_refusal = fact_refusal or RunFactRefusal(
                    reason=RUN_FACT_METRIC_UNAPPROVED, role=key
                )
                continue
            raise RetainedStorageError("retained_metric_unapproved")
        metric = metrics[given.metric_id]
        basis, factor = balance_basis(db, metric, approval, units)
        allow_censored = (
            (spec.calculation.method == "yield:v1" and key == "consumed_concentration")
            or (
                opening is not None
                and key == "concentration"
                and metric.species in opening.substrates
            )
            or (
                isinstance(spec.calculation, SpecificRateCalculation)
                and key == "species"
                and spec.calculation.parameters.direction == "consumption"
            )
        )
        view = RetainedInputView(key, given, spec.selection, basis, factor, allow_censored)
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
        if key in fact_inputs and fact_refusal is None:
            assert isinstance(reader, ChannelInputs)
            fact_refusal = run_fact_acquisition_refusal(
                db, run_id, key, reader, acquisitions[key], run.origin_ts_utc, run.origin_kind
            )
    frames = {key: acq.native_origin for key, (acq, _, _) in acquisitions.items() if acq}
    run_clock = bool(
        facts.sample_hours
        or facts.opening.inoculation_hours is not None
        or any(solution.declared_additions for solution in facts.solutions)
    )
    physical = any(frame.kind != "source_relative" for frame in frames.values())
    observations = {}
    quality = frozenset(spec.selection.quality)
    for key, (view, reader, _, approval, metric) in pending.items():
        acquisition, acq_reason, eligible = acquisitions[key]
        frame = acquisition.native_origin if acquisition else None
        relative = frame is not None and frame.kind == "source_relative"
        source_id = frame.data_source_id if relative else None
        alignment = source_alignment(db, run_id, source_id) if source_id else None
        incompatible = (
            relative
            and (
                (key in fact_inputs and run_clock)
                or not all(
                    other == frame or pending[role][2] == [source_id]
                    for role, other in frames.items()
                )
            )
            and (alignment is None or ((physical or run_clock) and run.origin_kind != "declared"))
        ) or (frame is not None and frame.kind == "absolute_utc" and run.origin_ts_utc is None)
        window_acquisition = acquisition
        if acquisition is not None and frame is not None and frame.kind == "manual_entry":
            window_acquisition = acquisition.model_copy(
                update={
                    "native_origin": CollectionOrigin(kind="sample_collection", schema_version=1)
                }
            )
        window = resolve_window(db, run, window_acquisition, spec.selection.window)
        unit_reason = output_reason(view, approval, units, metric=metric)
        reason = (
            acq_reason
            or unit_reason
            or window.reason
            or (ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE if incompatible else None)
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
            conversion_factor=str(view.root_factor) if view.root_factor else None,
            acquisition=acquisition,
            acquisition_reason=acq_reason,
            eligible_acquisition_count=eligible,
            output_unit_reason=unit_reason,
            window=window,
            selected_count=0,
            resolver_exclusions={},
            clock_alignment=alignment_evidence(alignment) if alignment else None,
            reason=reason,
        )
        records = reader.records(
            RecordContext(acquisition, reason is not None, view, units, run, checkpoint)
        )
        info, observations[key], generations = _collect(info, records, writer, quality)
        context.inputs[key] = info
        if isinstance(reader, AssayInputs):
            context.inputs[key] = _repeats(
                context, key, observations[key], opening.inoculation_hours if opening else None
            )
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
    result = evaluate_retained_balance(context, observations)
    for key in context.run_fact_inputs.keys() & result.accounting.keys():
        accounting = RetainedBalanceAccounting.model_validate(
            result.accounting[key], from_attributes=True
        )
        context.inputs[key] = context.inputs[key].model_copy(update={"accounting": accounting})
    encoded = canonical_bytes(context.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    if len(encoded) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    checkpoint()
    return context, result, tuple(evidence), tuple(references), tuple(proofs)


def preview_balance(
    db: Session,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV2,
    *,
    experiment_id: UUID,
    catalogue_plan: UUID,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> BalanceResponsePreview:
    """Resolve and evaluate an unsaved spec without publishing evidence."""
    context, result, evidence, _, _ = _stream(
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
        result=to_jsonable_python(result, fallback=dict),
    )


def prepare_retained_balance(
    bind: Engine,
    actor: Principal,
    run_id: UUID,
    spec_version_id: UUID,
    reservation: ScalarReservation,
    guard: PreparationGuard,
    *,
    catalogue_plan: PilotCataloguePlan | UUID,
    storage_root: Path,
) -> PreparedBalanceManifest:
    """Freeze a stored spec's inputs and chunk references for later publication."""
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as db:
        assert_live_response_authority(db, actor)
    deadline = monotonic() + RETAINED_BUDGET.wall_seconds

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise RetainedStorageError("retained_snapshot_timeout")
        guard.check_active()

    writer = _ChunkWriter(bind, actor, reservation, storage_root, checkpoint)
    with _scientific_snapshot(bind, guard, RETAINED_BUDGET) as db:
        spec, experiment_id = _pinned_spec(db, workspace_id, spec_version_id)
        snapshot, result, _, sources, proofs = _stream(
            db,
            workspace_id,
            run_id,
            spec,
            catalogue_plan,
            storage_root,
            checkpoint,
            experiment_id=experiment_id,
            writer=writer,
            version_id=spec_version_id,
        )
        writer.flush()
    context = BalanceManifestContext(reservation_id=reservation.held, **dict(snapshot))
    chunks = tuple(writer.chunks)
    manifest_id = uuid4()
    return PreparedBalanceManifest(
        manifest_id,
        context,
        chunks,
        sources,
        (*proofs, *writer.proofs),
        _root_digest(context, chunks, sources),
        acquisitions=tuple(
            ScientificManifestAcquisition(
                manifest_id=manifest_id,
                input_key=key,
                acquisition_id=info.acquisition.id,
                workspace_id=workspace_id,
                run_id=run_id,
            )
            for key, info in context.inputs.items()
            if info.acquisition is not None
        ),
        result=result,
    )
