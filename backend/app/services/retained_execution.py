"""Bounded preparation of retained scalar executions and previews."""

from __future__ import annotations

import json
import platform
from collections import Counter
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    assert_live_response_authority,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.db.transaction_budget import transaction_budget
from app.models.domain import Run
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateApproval
from app.schemas.retained_inputs import (
    RetainedManifestContext,
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedRateContext,
    RetainedScalarResult,
    RetainedSourceReference,
    ScalarSnapshotContext,
    ScalarSourceEvidence,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.services import retained_publication, retained_records
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.retained_channels import ChannelInputs
from app.services.retained_input_files import MAX_CHUNK_BYTES, MAX_CHUNKS, RetainedFile
from app.services.retained_reservation import ScalarReservation, retained_bytes
from app.services.retained_snapshot import (
    MAX_CONTEXT_BYTES,
    AssayInputs,
    RecordContext,
    catalogue,
    output_reason,
    resolve_window,
    retained_units,
    select_acquisition,
)
from app.services.retained_storage import RetainedStorageError, storage_transaction
from app.services.scientific_catalog import read_catalog_epoch, unit_evidence_fingerprints
from app.services.scientific_methods import Observation, evaluate, version_digest
from app.services.scientific_rate_units import log_chain_compatible, matching_rate_approval


@dataclass(frozen=True, slots=True)
class SnapshotBudget:
    """The immutable time, lock and row limits one streaming preparation may consume.

    Attributes:
        wall_seconds: Whole allowance for checkout, statements, hashing and computation.
        statement_ms: Ceiling for any single SQL statement.
        lock_ms: Ceiling for any single lock wait.
        row_limit: Largest eligible input row count the preparation may consume.
        count_before_extraction: Whether a capped count refuses an oversized input first.
    """

    wall_seconds: float
    statement_ms: int
    lock_ms: int
    row_limit: int
    count_before_extraction: bool


RETAINED_BUDGET = SnapshotBudget(
    wall_seconds=600,
    statement_ms=300_000,
    lock_ms=250,
    row_limit=25_000_000,
    count_before_extraction=False,
)
# The smallest observation the schema accepts encodes to more bytes than this, so the
# chunk ceiling refuses any input of more observations and the count can refuse it first.
LEAST_OBSERVATION_BYTES = 700
CHUNKED_OBSERVATIONS = MAX_CHUNKS * (MAX_CHUNK_BYTES // LEAST_OBSERVATION_BYTES)
PREVIEW_STATEMENT_MS = 5_000
PREVIEW_LOCK_MS = 250
PREVIEW_ROW_LIMIT = 1_000_000


RESOLVER_VERSION = 10
RESOLVER_IMPLEMENTATION_DIGEST = version_digest("resolver", RESOLVER_VERSION)


@dataclass(frozen=True, slots=True)
class _StreamedSnapshot:
    """What one bounded streaming preparation resolved, verified and evaluated."""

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
    """Open one read-only repeatable-read snapshot registered to ``guard`` under ``budget``."""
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
        # Closing only a Session bound to an external connection does not close its snapshot.
        guard.clear_backend()


def _stream_scalar_snapshot(
    db: Session,
    *,
    workspace_id: UUID,
    run_id: UUID,
    spec: ScientificSpecV1,
    catalogue_plan: PilotCataloguePlan,
    storage_root: Path,
    checkpoint: Callable[[], None],
    budget: SnapshotBudget,
    writer: retained_publication._ChunkWriter | None,
) -> _StreamedSnapshot:
    """Select, verify and evaluate one run's scalar inside an already open snapshot.

    Both preparations run this one path. ``writer`` is the durable chunk writer that
    retains every observation and provenance record; a preview passes none and keeps only
    the bounded source evidence the same verification produced.
    """
    run = db.execute(
        select(Run.id, Run.data_revision, Run.origin_ts_utc, Run.origin_kind).where(
            Run.id == run_id, Run.workspace_id == workspace_id
        )
    ).one_or_none()
    if run is None:
        raise workspace_not_found()
    epoch = read_catalog_epoch(db)
    metric, approval, units, report, fingerprint = catalogue(
        db, catalogue_plan, spec.input.metric_id
    )
    if spec.calculation.method == "rate:v1" and plan_admission_refusal(
        catalogue_plan.model_dump(mode="json"), spec=spec
    ):
        raise RetainedStorageError("retained_metric_unapproved")
    rate_relation = next(
        (
            pin
            for pin in catalogue_plan.rate_units or ()
            if pin.output_unit_id == spec.output.unit_id
        ),
        None,
    )
    unit_reason = output_reason(spec, approval, units, rate_relation)
    log_incompatible = ()
    if spec.calculation.method == "rate:v1" and spec.calculation.parameters.fit == "log_linear":
        log_incompatible = tuple(
            unit_id
            for unit_id in approval.source_unit_ids
            if not log_chain_compatible(unit_id, units)
        )
    fingerprints = unit_evidence_fingerprints(db)
    inputs = (
        ChannelInputs(db, workspace_id, run_id, metric, fingerprints)
        if spec.input.source_kind == "measurements"
        else AssayInputs(db, workspace_id, run_id, spec, fingerprints)
    )
    identities = inputs.source_ids(1025)
    if writer is not None:
        provenance = retained_records._provenance_scopes(inputs, workspace_id, run_id, identities)
        writer.reserve(
            retained_bytes(db, inputs.retained_size(), workspace_id, run_id, identities, provenance)
        )
    evidence, references, proofs, unavailable, source_ids = [], [], [], set(), []
    for source in retained_records._verified_sources(
        db,
        identities,
        workspace_id,
        run_id,
        storage_root=storage_root,
        checkpoint=checkpoint,
    ):
        source_ids.append(source.data_source_id)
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
    # Both paths stream provenance so both refuse an oversized record identically; only
    # the durable path retains what it read.
    retained_records._provenance(
        db,
        retained_records._provenance_scopes(inputs, workspace_id, run_id, source_ids),
        writer,
        checkpoint,
    )
    # Channel rows are read whole before their first record, so every path counts them first.
    if budget.count_before_extraction or isinstance(inputs, ChannelInputs):
        checkpoint()
        if inputs.exceeds(budget.row_limit):
            raise RetainedStorageError("retained_observation_limit")
        if writer is not None and inputs.exceeds(CHUNKED_OBSERVATIONS):
            raise RetainedStorageError("retained_chunk_limit")
    inputs.exclude(approval, unavailable, log_incompatible=log_incompatible)
    acquisition, acq_reason, acq_count = select_acquisition(
        db, workspace_id, run_id, spec, *inputs.eligible_acquisitions()
    )
    window = resolve_window(db, run, acquisition, spec)
    unresolved = bool(acq_reason or unit_reason or window.kind == "unresolved")
    counts = Counter()
    selected_count = 0

    def observations() -> Iterator[Observation]:
        nonlocal selected_count
        for record in inputs.records(
            RecordContext(acquisition, unresolved, spec, units, run, checkpoint)
        ):
            selected_count += 1
            if selected_count > budget.row_limit:
                raise RetainedStorageError("retained_observation_limit")
            if writer is not None:
                writer.append(record)
            if record.exclusion:
                counts[record.exclusion] += 1
            else:
                yield retained_records._observation(record)

    records = observations()
    result = evaluate(
        spec,
        retained_records._input(
            run_id, spec, acquisition, acq_reason, unit_reason, window, records
        ),
    )
    for _ in records:
        pass
    if writer is not None:
        writer.flush()
    if sum(counts.values()) + result.accounting.total != selected_count:
        raise RetainedStorageError("retained_accounting_mismatch")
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
        resolver_exclusions=dict(counts),
        result=RetainedScalarResult.from_result(result),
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
    catalogue_plan: PilotCataloguePlan,
    storage_root: Path,
) -> retained_publication.PreparedScalarExecution:
    """Freeze every selected-domain record and evaluate within one bounded scientific snapshot.

    The snapshot sizes the attempt and reserves through ``reservation`` before it writes a
    chunk; a caller that does not publish abandons ``reservation.reservation_id``.
    """
    require_capability_enabled("responses")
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
    context = RetainedManifestContext(reservation_id=reservation.held, **dict(snapshot.context))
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
    catalogue_plan: PilotCataloguePlan,
    storage_root: Path,
    deadline_monotonic: float,
) -> tuple[ScalarSnapshotContext, tuple[ScalarSourceEvidence, ...]]:
    """Evaluate one unsaved spec against live inputs and retain nothing.

    The same streaming core the durable path uses reads through ``preparation_guard``'s
    registered connection under the interactive budget. No reservation, chunk, manifest,
    result or job row is created, and the returned context carries no execution identity.
    """
    require_capability_enabled("responses")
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
