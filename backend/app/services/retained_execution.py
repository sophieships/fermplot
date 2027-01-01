from __future__ import annotations

import json
import platform
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.auth import (
    active_workspace,
    assert_live_response_authority,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.db.transaction_budget import transaction_budget
from app.models.domain import MeasurementType, Run
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval, RateApproval
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedManifestContext,
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedRateContext,
    RetainedScalarResult,
    RetainedSourceReference,
    RetainedWindow,
    ScalarCensoringBounds,
    ScalarSnapshotContext,
    ScalarSourceEvidence,
)
from app.schemas.scientific_specs import POINT_METHODS, ScientificSpecV1, evaluator_input_basis
from app.schemas.series import AcquisitionRead
from app.services import retained_publication, retained_records, scalar_formula
from app.services.formula_units import viable_sources
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.response_result_choices import result_choices
from app.services.retained_assays import AssayInputs, titer_partner_approval
from app.services.retained_catalogue import MAX_CONTEXT_BYTES, catalogue, retained_units
from app.services.retained_channels import ChannelInputs
from app.services.retained_input_files import MAX_CHUNK_BYTES, MAX_CHUNKS, RetainedFile
from app.services.retained_reservation import ScalarReservation, retained_bytes
from app.services.retained_snapshot import (
    RecordContext,
    SnapshotBudget,
    output_reason,
    resolve_window,
    select_acquisition,
)
from app.services.retained_storage import RetainedStorageError, storage_transaction
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.scientific_methods import ReasonCode, ScalarResult, evaluate, version_digest
from app.services.scientific_rate_units import log_chain_compatible, matching_rate_approval

RETAINED_BUDGET = SnapshotBudget(
    wall_seconds=600,
    statement_ms=300_000,
    lock_ms=250,
    row_limit=25_000_000,
    count_before_extraction=False,
)
# Valid observations encode to >700 bytes, so pre-extraction count can refuse inputs
# guaranteed to exceed MAX_CHUNKS * MAX_CHUNK_BYTES.
LEAST_OBSERVATION_BYTES = 700
CHUNKED_OBSERVATIONS = MAX_CHUNKS * (MAX_CHUNK_BYTES // LEAST_OBSERVATION_BYTES)
PREVIEW_STATEMENT_MS = 5_000
PREVIEW_LOCK_MS = 250
PREVIEW_ROW_LIMIT = 1_000_000


RESOLVER_VERSION = 15
RESOLVER_IMPLEMENTATION_DIGEST = version_digest("resolver", RESOLVER_VERSION)


@dataclass(frozen=True, slots=True)
class _StreamedSnapshot:
    context: ScalarSnapshotContext
    evidence: tuple[ScalarSourceEvidence, ...]
    references: tuple[RetainedSourceReference, ...]
    proofs: tuple[RetainedFile, ...]


@contextmanager
def _scientific_snapshot(
    bind: Engine,
    guard: retained_publication.PreparationGuard,
    budget: SnapshotBudget,
) -> Generator[Session]:
    try:
        with bind.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with (
                connection.begin(),
                transaction_budget(
                    connection,
                    timeout_ms=max(int(budget.wall_seconds * 1000), 1),
                    lock_timeout_ms=budget.lock_ms,
                    statement_timeout_ms=budget.statement_ms,
                ),
            ):
                connection.execute(text("SET TRANSACTION READ ONLY"))
                guard.register_backend(connection)
                with Session(connection, autoflush=False) as db:
                    yield db
    finally:
        guard.clear_backend()


def _stream_scalar_snapshot(
    db: Session,
    *,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV1,
    catalogue_plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    checkpoint: Callable[[], None],
    budget: SnapshotBudget,
    writer: retained_publication._ChunkWriter | None,
) -> _StreamedSnapshot:
    run = db.execute(
        select(
            Run.id, Run.data_revision, Run.origin_ts_utc, Run.origin_kind, Run.operation_mode
        ).where(Run.id == run_id, Run.workspace_id == workspace_id)
    ).one_or_none()
    if run is None:
        raise workspace_not_found()
    registration = catalogue_plan
    metric, approval, units, report, fingerprint, catalogue_plan, epoch = catalogue(
        db, catalogue_plan, spec.input.metric_id
    )
    if (
        spec.calculation.method == "rate:v1" or spec.formula is not None
    ) and plan_admission_refusal(catalogue_plan.model_dump(mode="json"), spec=spec) is not None:
        raise RetainedStorageError("retained_metric_unapproved")
    rate_relation = next(
        (
            pin
            for pin in catalogue_plan.rate_units or ()
            if pin.output_unit_id == spec.output.unit_id
        ),
        None,
    )
    unit_reason = output_reason(spec, approval, units, rate_relation, metric=metric)
    log_incompatible = ()
    if spec.calculation.method == "rate:v1" and spec.calculation.parameters.fit == "log_linear":
        log_incompatible = tuple(
            unit_id
            for unit_id in approval.source_unit_ids
            if not log_chain_compatible(unit_id, units)
        )
    fingerprints = unit_evidence_fingerprints(db)

    def reader(given: ScientificSpecV1, source: MeasurementType) -> ChannelInputs | AssayInputs:
        if given.input.source_kind == "measurements":
            return ChannelInputs(db, workspace_id, run_id, source, fingerprints)
        return AssayInputs(
            db,
            workspace_id,
            run_id,
            given,
            fingerprints,
            partner=titer_partner_approval(db, given, catalogue_plan),
        )

    inputs = reader(spec, metric)
    sources = [inputs]
    right = spec.formula.right.specification() if spec.formula and spec.formula.right else None
    partner_approval = partner_metric = None
    if right:
        partner_metric, partner_approval, *_ = catalogue(db, registration, right.input.metric_id)
        if (
            spec.formula
            and spec.formula.operation == "viable_area:v1"
            and not viable_sources(metric, partner_metric)
        ):
            unit_reason = ReasonCode.OUTPUT_UNIT_INCOMPATIBLE
        sources.append(reader(right, partner_metric))
    identities = sorted(
        {identity for source_input in sources for identity in source_input.source_ids(1025)}
    )
    provenance = [
        scope
        for source_input in sources
        for scope in retained_records._provenance_scopes(
            source_input, workspace_id, run_id, identities
        )
    ]
    if writer is not None:
        sizes = [source_input.retained_size() for source_input in sources]
        estimate = (sum(n for n, _ in sizes), sum(size for _, size in sizes))
        writer.reserve(retained_bytes(db, estimate, workspace_id, run_id, identities, provenance))
    evidence, references, proofs, unavailable = [], [], [], set()
    for source in retained_records._verified_sources(
        db,
        identities,
        workspace_id,
        run_id,
        storage_root=storage_root,
        checkpoint=checkpoint,
    ):
        if not source.available:
            unavailable.add(source.data_source_id)
        ordinal = (
            writer.append(
                RetainedProvenance(
                    category="source", identity=source.data_source_id, facts=source.facts
                )
            )
            if writer is not None
            else None
        )
        for role, original, proof in source.artifacts:
            uploaded_file_id = cast(UUID, source.uploaded_file_id)
            evidence.append(
                ScalarSourceEvidence(
                    data_source_id=source.data_source_id,
                    uploaded_file_id=uploaded_file_id,
                    role=role,
                    sha256=proof.sha256,
                    byte_length=proof.byte_length,
                )
            )
            if ordinal is not None:
                references.append(
                    RetainedSourceReference(
                        data_source_id=source.data_source_id,
                        uploaded_file_id=uploaded_file_id,
                        role=role,
                        original_storage_key=original,
                        storage_key=proof.storage_key,
                        sha256=proof.sha256,
                        byte_length=proof.byte_length,
                        provenance_chunk_ordinal=ordinal,
                    )
                )
                proofs.append(proof)
    # Run even when writer is None so preview enforces the same provenance limits as durable runs.
    retained_records._provenance(db, provenance, writer, checkpoint)
    selected_count = 0
    exclusions: Counter[ResolverReason] = Counter()

    def reduce_input(
        given: ScientificSpecV1,
        source_input: ChannelInputs | AssayInputs,
        approved: PilotMetricApproval,
        issue: ReasonCode | None,
        readings: scalar_formula.Readings,
        side: str,
    ) -> tuple[
        ScalarResult,
        AcquisitionRead | None,
        ReasonCode | None,
        int,
        RetainedWindow,
        ScalarCensoringBounds | None,
    ]:
        nonlocal selected_count
        remaining = budget.row_limit - selected_count
        # Channels buffer their points before yielding the first record.
        if budget.count_before_extraction or isinstance(source_input, ChannelInputs):
            checkpoint()
            if source_input.exceeds(remaining):
                raise RetainedStorageError("retained_observation_limit")
            if writer is not None and source_input.exceeds(CHUNKED_OBSERVATIONS - selected_count):
                raise RetainedStorageError("retained_chunk_limit")
        source_input.exclude(approved, unavailable, log_incompatible=log_incompatible)
        acquisition, acq_reason, acq_count = select_acquisition(
            db, workspace_id, run_id, given, *source_input.eligible_acquisitions()
        )
        window = resolve_window(db, run, acquisition, given.selection.window)
        unresolved = bool(acq_reason or issue or window.kind == "unresolved")
        endpoints_only = bool(
            spec.formula and spec.formula.operation in POINT_METHODS | {"change_difference:v1"}
        )
        stream = retained_records.ScalarObservationStream(
            given, window, endpoints_only=endpoints_only
        )
        if isinstance(source_input, ChannelInputs):
            bounds = stream.bounds
            source_input.apply_clock_gaps(
                float(bounds[0]) if bounds else None, float(bounds[1]) if bounds else None
            )
        raw = source_input.records(
            RecordContext(acquisition, unresolved, given, units, run, checkpoint)
        )
        records = stream.observations(
            readings.capture(raw, given, window, side, endpoints_only=endpoints_only)
            if spec.formula
            else raw,
            limit=remaining,
            writer=writer,
        )
        base = (
            given.model_copy(update={"formula": None, "output": evaluator_input_basis(given)})
            if given.formula
            else given
        )
        result = evaluate(
            base,
            retained_records._input(run_id, given, acquisition, acq_reason, issue, window, records),
        )
        for _ in records:
            pass
        if sum(stream.exclusions.values()) + result.accounting.total != stream.selected_count:
            raise RetainedStorageError("retained_accounting_mismatch")
        selected_count += stream.selected_count
        exclusions.update(stream.exclusions)
        return result, acquisition, acq_reason, acq_count, window, stream.censoring_bounds()

    a, b = scalar_formula.Readings(), scalar_formula.Readings()
    result, acquisition, acq_reason, acq_count, window, censoring = reduce_input(
        spec, inputs, approval, unit_reason, a, "left"
    )
    partner = partner_acquisition = partner_bounds = None
    if right and partner_approval and partner_metric is not None:
        other_issue = output_reason(right, partner_approval, units, metric=partner_metric)
        partner, partner_acquisition, *_, partner_bounds = reduce_input(
            right, sources[1], partner_approval, other_issue, b, "right"
        )
    if spec.formula:
        censoring = scalar_formula.combined_limits(
            result, censoring, partner, partner_bounds, spec.formula.operation
        )
    if writer is not None:
        writer.flush()
    context = ScalarSnapshotContext(
        workspace_id=workspace_id,
        run_id=run_id,
        run_revision=str(run.data_revision),
        run_origin_ts_utc=run.origin_ts_utc,
        run_origin_kind=run.origin_kind,
        catalogue_fingerprint=fingerprint,
        catalogue_epoch=epoch,
        plan=RetainedPlanIdentity(
            schema_version=2,
            plan_digest=report["plan_digest"],
            catalogue_digest=report["catalogue_digest"],
            reviewer=catalogue_plan.reviewer,
            reviewed_at=catalogue_plan.reviewed_at,
            consumed_approval=approval
            if spec.calculation.method == "rate:v1"
            else approval.model_copy(update={"rate_approvals": None}),
        ),
        spec=spec,
        metric=json.loads(
            json.dumps(
                next(
                    item
                    for item in report["definitions"]["measurement_types"]
                    if item["id"] == metric.id
                ),
                default=str,
            )
        ),
        units=retained_units(units),
        rate=RetainedRateContext(
            relation=rate_relation,
            approval=cast(RateApproval, matching_rate_approval(spec, approval)),
        )
        if spec.calculation.method == "rate:v1"
        and rate_relation is not None
        and matching_rate_approval(spec, approval) is not None
        else None,
        acquisition=acquisition,
        acquisition_reason=acq_reason,
        eligible_acquisition_count=acq_count,
        output_unit_reason=unit_reason,
        window=window,
        selected_count=selected_count,
        partner_approval=partner_approval,
        partner_acquisition=partner_acquisition,
        resolver_exclusions=dict(exclusions),
        censoring_bounds=censoring,
        result=scalar_formula.calculate(
            spec,
            units,
            metric.quantity_kind,
            result,
            partner,
            a,
            b,
            acquisition,
            partner_acquisition,
            censoring,
        )
        if spec.formula
        else RetainedScalarResult.from_result(result),
        runtime_python=platform.python_version(),
        runtime_implementation=platform.python_implementation(),
        resolver_implementation_digest=RESOLVER_IMPLEMENTATION_DIGEST,
    )
    return _StreamedSnapshot(context, tuple(evidence), tuple(references), tuple(proofs))


def prepare_retained_scalar(
    bind: Engine,
    actor: Principal,
    run_id: UUID,
    spec: ScientificSpecV1,
    reservation: ScalarReservation,
    attempt_guard: retained_publication.AttemptGuard,
    *,
    catalogue_plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    spec_version_id: UUID | None = None,
    run_quantity: bool = False,
) -> retained_publication.PreparedScalarExecution:
    """Stream and freeze scalar evidence under a caller-held reservation without publishing it."""
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as authority_db:
        assert_live_response_authority(authority_db, actor)
    deadline = monotonic() + RETAINED_BUDGET.wall_seconds

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise RetainedStorageError("retained_snapshot_timeout")
        attempt_guard.check_active()

    writer = retained_publication._ChunkWriter(bind, actor, reservation, storage_root, checkpoint)
    with _scientific_snapshot(bind, attempt_guard, RETAINED_BUDGET) as db:
        snapshot = _stream_scalar_snapshot(
            db,
            workspace_id=workspace_id,
            run_id=run_id,
            spec=spec,
            catalogue_plan=catalogue_plan,
            storage_root=storage_root,
            checkpoint=checkpoint,
            budget=RETAINED_BUDGET,
            writer=writer,
        )
        choices = (
            result_choices(db, spec_version_id, snapshot.context, run_quantity=run_quantity)
            if spec_version_id is not None
            else None
        )
    context_data = dict(snapshot.context)
    context_data["choices"] = choices
    context = RetainedManifestContext(reservation_id=reservation.held, **context_data)
    context_bytes = canonical_bytes(context.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    if len(context_bytes) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    chunks = tuple(writer.chunks)
    return retained_publication.PreparedScalarExecution(
        manifest_id=uuid4(),
        execution_id=uuid4(),
        result_id=uuid4(),
        context=context,
        chunks=chunks,
        sources=snapshot.references,
        file_proofs=(*snapshot.proofs, *writer.proofs),
        root_sha256=retained_publication._root_digest(context, chunks, snapshot.references),
    )


def prepare_scalar_preview(
    bind: Engine,
    actor: Principal,
    run_id: UUID,
    spec: ScientificSpecV1,
    preparation_guard: retained_publication.PreparationGuard,
    *,
    catalogue_plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    deadline_monotonic: float,
) -> tuple[ScalarSnapshotContext, tuple[ScalarSourceEvidence, ...]]:
    """Evaluate an unsaved spec in a bounded snapshot registered to the preparation guard.

    Registering the snapshot lets the reaper stop the read. Returns the result in memory
    without creating retained evidence.
    """
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as authority_db:
        assert_live_workspace_authority(authority_db, actor, "scientist")

    def checkpoint() -> None:
        if monotonic() >= deadline_monotonic:
            raise RetainedStorageError("retained_snapshot_timeout")
        preparation_guard.check_active()

    checkpoint()
    budget = SnapshotBudget(
        wall_seconds=deadline_monotonic - monotonic(),
        statement_ms=PREVIEW_STATEMENT_MS,
        lock_ms=PREVIEW_LOCK_MS,
        row_limit=PREVIEW_ROW_LIMIT,
        count_before_extraction=True,
    )
    with _scientific_snapshot(bind, preparation_guard, budget) as db:
        snapshot = _stream_scalar_snapshot(
            db,
            workspace_id=workspace_id,
            run_id=run_id,
            spec=spec,
            catalogue_plan=catalogue_plan,
            storage_root=storage_root,
            checkpoint=checkpoint,
            budget=budget,
            writer=None,
        )
    context_bytes = canonical_bytes(snapshot.context.model_dump(mode="json"), ASCII_COMPACT_FINITE)
    if len(context_bytes) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    return snapshot.context, snapshot.evidence
