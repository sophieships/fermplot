"""Retained scalar preparation, atomic publication and immutable-input replay."""

from __future__ import annotations

import hashlib
import json
import math
import platform
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, func, null, or_, select, text
from sqlalchemy.orm import Session, SessionTransaction

from app.core.authorization import (
    active_workspace,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.db.transaction_budget import transaction_budget
from app.models.domain import (
    Acquisition,
    AnalysisResult,
    AnalysisRun,
    AuditAction,
    CurationAction,
    DataSource,
    MetricMapping,
    RetainedStorageCapacity,
    Run,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.retained_inputs import (
    RetainedChunkReference,
    RetainedManifestContext,
    RetainedObservation,
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedScalarResult,
    RetainedSourceReference,
    RetainedWindow,
    ScalarSnapshotContext,
    ScalarSourceEvidence,
    canonical_retained_bytes,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import AcquisitionRead
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import AnalysisWarning, AnalysisWarningCode
from app.services.retained_input_files import (
    MAX_CHUNK_BYTES,
    RetainedFile,
    assert_retained_file_unchanged,
    read_retained_chunk,
    retained_relative_key,
    verify_retained_file,
)
from app.services.retained_snapshot import (
    MAX_CONTEXT_BYTES,
    bounded_json,
    catalogue,
    eligibility,
    observation_query,
    observation_records,
    output_reason,
    resolve_window,
    retained_units,
    select_acquisition,
)
from app.services.retained_storage import (
    RetainedStorageError,
    lock_scientific_reservation,
    retained_file_exclusion,
    storage_transaction,
    store_scientific_chunk,
)
from app.services.scientific_catalog import fence_catalog_epoch, read_catalog_epoch
from app.services.scientific_methods import (
    METHOD_REGISTRY,
    ReasonCode,
    Observation,
    ResolvedAcquisition,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
    evaluate,
)


class PreparationGuard(Protocol):
    """Token-fenced ownership of the scientific connection every preparation reads through."""

    def register_backend(self, connection: Connection) -> None:
        """Register the actual science backend with its own token before any reads."""
        ...

    def clear_backend(self) -> None:
        """Conditionally clear this owner's registration after its connection has closed."""
        ...

    def check_active(self) -> None:
        """Reject cancellation, expired lease or superseded ownership at a bounded checkpoint."""
        ...


class AttemptGuard(PreparationGuard, Protocol):
    """A preparation guard that also fences the durable publication transaction."""

    def fence_publication(self, db: Session) -> None:
        """Hold response, job, attempt and active-plan authority through the caller's commit."""
        ...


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
PREVIEW_STATEMENT_MS = 5_000
PREVIEW_LOCK_MS = 250
PREVIEW_ROW_LIMIT = 1_000_000


@dataclass(frozen=True, slots=True)
class PreparedScalarExecution:
    """A complete immutable snapshot whose graph has not yet been published."""

    manifest_id: UUID
    execution_id: UUID
    result_id: UUID
    context: RetainedManifestContext
    chunks: tuple[RetainedChunkReference, ...]
    sources: tuple[RetainedSourceReference, ...]
    file_proofs: tuple[RetainedFile, ...]
    root_sha256: str


@dataclass(frozen=True, slots=True)
class PublishedScalarExecution:
    """Published history identity and the generation against which it was computed."""

    execution_id: UUID
    result_id: UUID
    manifest_id: UUID
    run_revision: str
    catalog_fingerprint: str
    catalog_epoch: int
    generation_matches: bool


@dataclass(frozen=True, slots=True)
class RetainedPublication:
    """Private accounting and authority locks bound to exactly one active transaction."""

    db: Session
    transaction: SessionTransaction
    actor: Principal
    prepared: PreparedScalarExecution
    storage_root: Path
    capacity: RetainedStorageCapacity
    budget: ScientificStorageBudget
    reservation: ScientificStorageReservation


class _ChunkWriter:
    def __init__(self, bind, actor, reservation_id, storage_root, checkpoint):
        self.bind, self.actor, self.reservation_id = bind, actor, reservation_id
        self.storage_root, self.checkpoint = storage_root, checkpoint
        self.chunks: list[RetainedChunkReference] = []
        self.proofs: list[RetainedFile] = []
        self.buffer = bytearray()
        self.count = 0
        self.kind = None

    def append(self, record: RetainedObservation | RetainedProvenance) -> int:
        kind = "observations" if isinstance(record, RetainedObservation) else "provenance"
        encoded = canonical_retained_bytes(record) + b"\n"
        if len(encoded) > MAX_CHUNK_BYTES:
            raise RetainedStorageError("retained_record_limit")
        if self.kind != kind or len(self.buffer) + len(encoded) > MAX_CHUNK_BYTES:
            self.flush()
        if len(self.chunks) >= 512:
            raise RetainedStorageError("retained_chunk_limit")
        self.kind = kind
        self.buffer.extend(encoded)
        self.count += 1
        return len(self.chunks)

    def flush(self):
        if not self.buffer:
            return
        self.checkpoint()
        blob_id, proof = store_scientific_chunk(
            self.bind,
            self.actor,
            self.reservation_id,
            bytes(self.buffer),
            storage_root=self.storage_root,
            checkpoint=self.checkpoint,
        )
        self.chunks.append(
            RetainedChunkReference(
                ordinal=len(self.chunks),
                blob_id=blob_id,
                storage_key=proof.storage_key,
                sha256=proof.sha256,
                byte_length=proof.byte_length,
                record_count=self.count,
                kind=self.kind,
            )
        )
        self.proofs.append(proof)
        self.buffer.clear()
        self.count = 0


def _resolver_digest() -> str:
    from importlib.metadata import version

    paths = (
        Path(__file__),
        Path(__file__).with_name("retained_snapshot.py"),
        Path(__file__).with_name("unit_conversion.py"),
        Path(__file__).with_name("scientific_eligibility.py"),
        Path(__file__).parent.parent / "schemas" / "retained_inputs.py",
    )
    return hashlib.sha256(
        b"\0".join(
            [
                *(path.read_bytes() for path in paths),
                version("pydantic").encode(),
                version("sqlalchemy").encode(),
            ]
        )
    ).hexdigest()


RESOLVER_IMPLEMENTATION_DIGEST = _resolver_digest()


def _root_digest(context, chunks, sources) -> str:
    return hashlib.sha256(
        canonical_retained_bytes(
            {
                "schema_version": 1,
                "context": context.model_dump(mode="json"),
                "chunks": [item.model_dump(mode="json") for item in chunks],
                "sources": [item.model_dump(mode="json") for item in sources],
            }
        )
    ).hexdigest()


def _bounded_facts(db, model, identity, *scope):
    value, size = bounded_json(func.to_jsonb(model.__table__.table_valued()))
    row = db.execute(select(value, size).where(model.id == identity, *scope)).first()
    if row is None:
        return None
    if row[1] > MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_record_limit")
    return row[0]


@dataclass(frozen=True, slots=True)
class _VerifiedSource:
    """One selected source's recorded facts and the artifact proofs that verified it."""

    data_source_id: UUID
    uploaded_file_id: UUID | None
    facts: dict
    artifacts: tuple[tuple[str, str, RetainedFile], ...]

    @property
    def available(self) -> bool:
        """Whether every declared artifact of this source was found and matched its digest."""
        return self.facts["retained_state"] == "verified"


def _verified_sources(db, base, workspace_id, run_id, *, storage_root, checkpoint):
    identities = list(
        db.scalars(
            select(base.c.data_source_id)
            .where(base.c.data_source_id.is_not(None))
            .distinct()
            .order_by(base.c.data_source_id)
            .limit(1025)
        )
    )
    if len(identities) > 1024:
        raise RetainedStorageError("retained_source_limit")
    verified = 0
    for identity in identities:
        checkpoint()
        source = _bounded_facts(
            db,
            DataSource,
            identity,
            DataSource.workspace_id == workspace_id,
            DataSource.run_id == run_id,
        )
        if source is None:
            raise workspace_not_found("Source not found")
        uploaded_id = UUID(source["uploaded_file_id"]) if source["uploaded_file_id"] else None
        uploaded = (
            _bounded_facts(db, UploadedFile, uploaded_id, UploadedFile.workspace_id == workspace_id)
            if uploaded_id
            else None
        )
        facts = {"source": source, "uploaded_file": uploaded, "retained_state": "verified"}
        artifacts = []
        if not uploaded or not uploaded["file_path"] or not source["checksum"]:
            facts["retained_state"] = "retained_source_unavailable"
        else:
            artifacts.append(("original_upload", uploaded["file_path"], source["checksum"]))
            metadata = uploaded.get("upload_metadata") or {}
            truth_path = metadata.get("synthetic_truth_path")
            truth_digest = (metadata.get("manifest") or {}).get("truth_sha256")
            if truth_path or truth_digest:
                if not truth_path or not truth_digest:
                    facts["retained_state"] = "retained_source_unavailable"
                    artifacts = []
                else:
                    artifacts.append(("synthetic_truth", truth_path, truth_digest))
        checked = []
        if artifacts:
            keys = [
                (role, original, retained_relative_key(original, storage_root=storage_root), digest)
                for role, original, digest in artifacts
            ]
            with retained_file_exclusion(
                storage_root, tuple(storage_root / item[2] for item in keys)
            ):
                try:
                    for role, original, key, digest in keys:
                        proof = verify_retained_file(
                            storage_root, key, digest, checkpoint=checkpoint
                        )
                        checked.append((role, original, proof))
                except FileNotFoundError:
                    facts["retained_state"] = "retained_source_unavailable"
                    checked = []
        verified += len(checked)
        if verified > 1024:
            raise RetainedStorageError("retained_source_limit")
        yield _VerifiedSource(identity, uploaded_id, facts, tuple(checked))


def _provenance(db, base, workspace_id, run_id, source_ids, writer, checkpoint):
    acq_ids = select(base.c.acquisition_id).where(base.c.acquisition_id.is_not(None)).distinct()
    for model, condition, category in (
        (
            Acquisition,
            Acquisition.id.in_(acq_ids)
            & (Acquisition.workspace_id == workspace_id)
            & (Acquisition.run_id == run_id),
            "acquisition",
        ),
        (
            MetricMapping,
            MetricMapping.id.in_(
                select(base.c.metric_mapping_id).where(base.c.metric_mapping_id.is_not(None))
            )
            & MetricMapping.data_source_id.in_(source_ids),
            "normalization_mapping",
        ),
        (
            CurationAction,
            (CurationAction.workspace_id == workspace_id)
            & or_(
                False,
                *[
                    CurationAction.target_identity.contains([pattern])
                    for source_id in source_ids
                    for pattern in (
                        {"kind": "column", "data_source_id": str(source_id)},
                        {"primary": {"data_source_id": str(source_id)}},
                    )
                ]
            ),
            "curation",
        ),
    ):
        if category == "curation" and not source_ids:
            continue
        value, size = bounded_json(func.to_jsonb(model.__table__.table_valued()))
        statement = (
            select(model.id, value, size)
            .where(condition)
            .order_by(model.id)
            .execution_options(yield_per=1, stream_results=True)
        )
        with db.execute(statement) as cursor:
            for identity, facts, length in cursor:
                checkpoint()
                if length > MAX_CHUNK_BYTES:
                    raise RetainedStorageError("retained_record_limit")
                if writer is not None:
                    writer.append(
                        RetainedProvenance(category=category, identity=identity, facts=facts)
                    )


def _input(
    run_id: UUID,
    spec: ScientificSpecV1,
    acquisition: AcquisitionRead | None,
    acquisition_reason: ReasonCode | None,
    output_unit_reason: ReasonCode | None,
    window: RetainedWindow,
    observations: Iterable[Observation],
) -> RunEvaluationInput:
    instance = None
    if window.kind == "unresolved":
        instance = Unresolved(window.reason)
    elif window.kind == "phase":
        instance = ResolvedInterval(window.instance_id, window.start_hours, window.end_hours)
    elif window.kind == "event":
        instance = ResolvedEventInstant(window.instance_id, window.event_hours)
    return RunEvaluationInput(
        run_id=run_id,
        acquisition=ResolvedAcquisition(acquisition.id)
        if acquisition
        else Unresolved(acquisition_reason),
        values_unit_id=Unresolved(output_unit_reason)
        if output_unit_reason
        else spec.output.unit_id,
        values_dimensionless=spec.output.dimensionless and output_unit_reason is None,
        observations=observations,
        window_instance=instance,
    )


def _observation(record: RetainedObservation) -> Observation:
    native = record.evaluation_time_hours.decode()
    return Observation(
        origin_id=canonical_retained_bytes(record.origin).decode(),
        acquisition_id=record.acquisition_id,
        quality=record.quality,
        value=record.output_value.decode(),
        time_hours=native if native is not None and math.isfinite(native) else None,
    )


@dataclass(frozen=True, slots=True)
class _StreamedSnapshot:
    """What one bounded streaming preparation resolved, verified and evaluated."""

    context: ScalarSnapshotContext
    evidence: tuple[ScalarSourceEvidence, ...]
    references: tuple[RetainedSourceReference, ...]
    proofs: tuple[RetainedFile, ...]


@contextmanager
def _scientific_snapshot(bind: Engine, guard: PreparationGuard, budget: SnapshotBudget):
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
    writer: _ChunkWriter | None,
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
        raise workspace_not_found("Run not found")
    epoch = read_catalog_epoch(db)
    metric, approval, units, report, fingerprint = catalogue(
        db, catalogue_plan, spec.input.metric_id
    )
    base = observation_query(workspace_id, run_id, spec, fingerprint)
    evidence, references, proofs, unavailable, source_ids = [], [], [], set(), []
    for source in _verified_sources(
        db, base, workspace_id, run_id, storage_root=storage_root, checkpoint=checkpoint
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
            evidence.append(
                ScalarSourceEvidence(
                    data_source_id=source.data_source_id,
                    uploaded_file_id=source.uploaded_file_id,
                    role=role,
                    sha256=proof.sha256,
                    byte_length=proof.byte_length,
                )
            )
            if ordinal is not None:
                references.append(
                    RetainedSourceReference(
                        data_source_id=source.data_source_id,
                        uploaded_file_id=source.uploaded_file_id,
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
    _provenance(db, base, workspace_id, run_id, source_ids, writer, checkpoint)
    reason = eligibility(base, approval, unavailable)
    if budget.count_before_extraction:
        checkpoint()
        eligible = db.scalar(
            select(func.count()).select_from(
                select(base.c.id).limit(budget.row_limit + 1).subquery()
            )
        )
        if eligible > budget.row_limit:
            raise RetainedStorageError("retained_observation_limit")
    acquisition, acq_reason, acq_count = select_acquisition(
        db, workspace_id, run_id, spec, base, reason
    )
    window = resolve_window(db, run, acquisition, spec)
    unit_reason = output_reason(spec, approval, units)
    unresolved = bool(acq_reason or unit_reason or window.kind == "unresolved")
    counts = Counter()
    selected_count = 0

    def observations():
        nonlocal selected_count
        for record in observation_records(
            db,
            base,
            reason,
            acquisition=acquisition,
            context_unresolved=unresolved,
            spec=spec,
            units=units,
            run=run,
            checkpoint=checkpoint,
        ):
            selected_count += 1
            if selected_count > budget.row_limit:
                raise RetainedStorageError("retained_observation_limit")
            if writer is not None:
                writer.append(record)
            if record.exclusion:
                counts[record.exclusion] += 1
            else:
                yield _observation(record)

    records = observations()
    result = evaluate(
        spec, _input(run_id, spec, acquisition, acq_reason, unit_reason, window, records)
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
            schema_version=1,
            plan_digest=report["plan_digest"],
            catalogue_digest=report["catalogue_digest"],
            reviewer=catalogue_plan.reviewer,
            reviewed_at=catalogue_plan.reviewed_at,
            consumed_approval=approval,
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
    reservation_id: UUID,
    attempt_guard: AttemptGuard,
    *,
    catalogue_plan: PilotCataloguePlan,
    storage_root: Path,
) -> PreparedScalarExecution:
    """Freeze every selected-domain record and evaluate within one bounded scientific snapshot."""
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as authority_db:
        assert_live_workspace_authority(authority_db, actor, "scientist")
        reservation = authority_db.scalar(
            select(ScientificStorageReservation).where(
                ScientificStorageReservation.id == reservation_id,
                ScientificStorageReservation.workspace_id == workspace_id,
                ScientificStorageReservation.purpose == "scalar",
                ScientificStorageReservation.state == "active",
            )
        )
        if reservation is None:
            raise RetainedStorageError("retained_reservation_missing")
    deadline = monotonic() + RETAINED_BUDGET.wall_seconds

    def checkpoint():
        if monotonic() >= deadline:
            raise RetainedStorageError("retained_snapshot_timeout")
        attempt_guard.check_active()

    writer = _ChunkWriter(bind, actor, reservation_id, storage_root, checkpoint)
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
    context = RetainedManifestContext(reservation_id=reservation_id, **dict(snapshot.context))
    if len(canonical_retained_bytes(context)) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    chunks = tuple(writer.chunks)
    return PreparedScalarExecution(
        manifest_id=uuid4(),
        execution_id=uuid4(),
        result_id=uuid4(),
        context=context,
        chunks=chunks,
        sources=snapshot.references,
        file_proofs=(*snapshot.proofs, *writer.proofs),
        root_sha256=_root_digest(context, chunks, snapshot.references),
    )


def prepare_scalar_preview(
    bind: Engine,
    actor: Principal,
    run_id: UUID,
    spec: ScientificSpecV1,
    preparation_guard: PreparationGuard,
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

    def checkpoint():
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
    if len(canonical_retained_bytes(snapshot.context)) > MAX_CONTEXT_BYTES:
        raise RetainedStorageError("retained_context_limit")
    return snapshot.context, snapshot.evidence


def begin_retained_publication(
    db: Session,
    actor: Principal,
    prepared: PreparedScalarExecution,
    *,
    storage_root: Path,
) -> RetainedPublication:
    """Acquire the authority/accounting prefix before a response owner locks its Experiment."""
    transaction = db.get_transaction()
    if transaction is None or not transaction.is_active or db.in_nested_transaction():
        raise ValueError("retained publication requires an active outer transaction")
    require_capability_enabled("responses")
    workspace_id = active_workspace(actor).id
    if prepared.context.workspace_id != workspace_id:
        raise workspace_not_found("Execution not found")
    if prepared.root_sha256 != _root_digest(prepared.context, prepared.chunks, prepared.sources):
        raise RetainedStorageError("retained_manifest_digest_mismatch")
    assert_live_workspace_authority(db, actor, "scientist")
    capacity, budget, reservation = lock_scientific_reservation(
        db, workspace_id, prepared.context.reservation_id, storage_root=storage_root
    )
    return RetainedPublication(
        db, transaction, actor, prepared, storage_root, capacity, budget, reservation
    )


def resolver_exclusion_warnings(counts: Mapping[str, int]) -> list[AnalysisWarning]:
    """One canonical analysis warning per resolver reason that excluded selected records."""
    return [
        {
            "code": AnalysisWarningCode.RESOLVER_EXCLUSION.value,
            "message": (
                f"{count} selected record{'' if count == 1 else 's'} "
                f"excluded by the resolver: {reason}"
            ),
            "detail": {"reason": reason, "count": count},
        }
        for reason, count in sorted(counts.items())
        if count
    ]


def publish_retained_scalar(
    db: Session,
    publication: RetainedPublication,
    attempt_guard: AttemptGuard,
) -> PublishedScalarExecution:
    """Attach a complete retained graph after Experiment, before response/job/catalogue fences."""
    if (
        publication.db is not db
        or db.get_transaction() is not publication.transaction
        or not publication.transaction.is_active
        or db.in_nested_transaction()
    ):
        raise ValueError("retained publication belongs to another or inactive transaction")
    prepared, actor, storage_root = (
        publication.prepared,
        publication.actor,
        publication.storage_root,
    )
    context = prepared.context
    workspace_id = context.workspace_id
    source_ids = sorted(
        {item.data_source_id for item in prepared.sources}, key=lambda item: item.int
    )
    upload_ids = sorted(
        {item.uploaded_file_id for item in prepared.sources}, key=lambda item: item.int
    )
    sources = dict(
        db.execute(
            select(DataSource.id, DataSource.checksum)
            .where(
                DataSource.id.in_(source_ids),
                DataSource.workspace_id == workspace_id,
                DataSource.run_id == context.run_id,
            )
            .order_by(DataSource.id)
            .with_for_update(read=True)
        ).all()
    )
    uploads = dict(
        db.execute(
            select(UploadedFile.id, UploadedFile.file_path)
            .where(
                UploadedFile.id.in_(upload_ids),
                UploadedFile.workspace_id == workspace_id,
            )
            .order_by(UploadedFile.id)
            .with_for_update(read=True)
        ).all()
    )
    if len(sources) != len(source_ids) or len(uploads) != len(upload_ids):
        raise workspace_not_found("Retained source not found")
    for reference in prepared.sources:
        if reference.role == "original_upload" and (
            sources[reference.data_source_id] != reference.sha256
            or uploads[reference.uploaded_file_id] != reference.original_storage_key
        ):
            raise RetainedStorageError("retained_source_changed")
    revision = db.scalar(
        select(Run.data_revision)
        .where(Run.id == context.run_id, Run.workspace_id == workspace_id)
        .with_for_update()
    )
    if revision is None:
        raise workspace_not_found("Run not found")
    attempt_guard.fence_publication(db)
    fence_catalog_epoch(db, context.catalogue_epoch)
    for proof in prepared.file_proofs:
        attempt_guard.check_active()
        assert_retained_file_unchanged(storage_root, proof)
    if publication.reservation.state != "active":
        raise RetainedStorageError("retained_reservation_inactive")
    manifest = ScientificInputManifest(
        id=prepared.manifest_id,
        workspace_id=workspace_id,
        run_id=context.run_id,
        acquisition_id=context.acquisition.id if context.acquisition else None,
        schema_version=1,
        root_sha256=prepared.root_sha256,
        context=context.model_dump(mode="json"),
        observed_count=context.selected_count,
        chunk_count=len(prepared.chunks),
        chunk_bytes=sum(item.byte_length for item in prepared.chunks),
        source_count=len(prepared.sources),
    )
    db.add(manifest)
    db.flush()
    db.add_all(
        [
            ScientificManifestChunk(
                manifest_id=manifest.id,
                workspace_id=workspace_id,
                ordinal=item.ordinal,
                blob_id=item.blob_id,
                record_count=item.record_count,
                kind=item.kind,
                byte_length=item.byte_length,
            )
            for item in prepared.chunks
        ]
    )
    db.flush()
    db.add_all(
        [
            ScientificManifestSource(
                manifest_id=manifest.id,
                workspace_id=workspace_id,
                **item.model_dump(),
            )
            for item in prepared.sources
        ]
    )
    db.flush()
    db.add(
        AnalysisRun(
            id=prepared.execution_id,
            workspace_id=workspace_id,
            run_id=context.run_id,
            input_manifest_id=manifest.id,
            analysis_type="scientific_scalar",
            method_version=context.spec.calculation.method,
            parameters=context.spec.model_dump(mode="json"),
            input_query={"manifest_id": str(manifest.id), "root_sha256": prepared.root_sha256},
            input_measurement_ids=null(),
            quality_filter=list(context.spec.selection.quality),
            status="completed",
            created_by=actor.display_name,
        )
    )
    db.flush()
    db.add(
        AnalysisResult(
            id=prepared.result_id,
            analysis_run_id=prepared.execution_id,
            result_type="scientific_scalar",
            measurement_type_id=context.spec.input.metric_id,
            scalar_outputs=context.result.model_dump(mode="json"),
            window_outputs=null(),
            warnings=resolver_exclusion_warnings(context.resolver_exclusions),
        )
    )
    remaining = publication.reservation.remaining_bytes
    publication.capacity.reserved_bytes -= remaining
    publication.budget.reserved_bytes -= remaining
    publication.reservation.remaining_bytes = 0
    publication.reservation.state = "published"
    publication.reservation.finished_at = datetime.now(timezone.utc)
    db.flush()
    audited = log_event(
        db,
        ctx=AuditContext(actor_name=actor.display_name, source="worker"),
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(context.run_id),
        after={
            "operation": "scientific_scalar",
            "execution_id": str(prepared.execution_id),
            "result_id": str(prepared.result_id),
            "manifest_id": str(manifest.id),
            "root_sha256": prepared.root_sha256,
        },
        workspace_id=workspace_id,
        strict=True,
    )
    if not audited:
        raise RetainedStorageError("retained_audit_failed")
    return PublishedScalarExecution(
        execution_id=prepared.execution_id,
        result_id=prepared.result_id,
        manifest_id=manifest.id,
        run_revision=context.run_revision,
        catalog_fingerprint=context.catalogue_fingerprint,
        catalog_epoch=context.catalogue_epoch,
        generation_matches=str(revision) == context.run_revision,
    )


def _load_retained_execution(db, workspace_id, execution_id):
    row = db.execute(
        select(AnalysisRun.input_manifest_id, AnalysisResult.id)
        .join(
            AnalysisResult,
            AnalysisResult.analysis_run_id == AnalysisRun.id,
        )
        .where(
            AnalysisRun.id == execution_id,
            AnalysisRun.workspace_id == workspace_id,
            AnalysisRun.analysis_type == "scientific_scalar",
        )
    ).one_or_none()
    if row is None:
        raise workspace_not_found("Execution not found")
    manifest = db.scalar(
        select(ScientificInputManifest).where(
            ScientificInputManifest.id == row.input_manifest_id,
            ScientificInputManifest.workspace_id == workspace_id,
        )
    )
    if manifest is None:
        raise RetainedStorageError("retained_manifest_missing")
    try:
        context = RetainedManifestContext.model_validate_json(json.dumps(manifest.context))
    except ValidationError:
        raise RetainedStorageError("retained_manifest_encoding") from None
    chunk_rows = db.execute(
        select(ScientificManifestChunk, ScientificBlob)
        .join(
            ScientificBlob,
            ScientificBlob.id == ScientificManifestChunk.blob_id,
        )
        .where(
            ScientificManifestChunk.manifest_id == manifest.id,
            ScientificManifestChunk.workspace_id == workspace_id,
            ScientificBlob.workspace_id == workspace_id,
        )
        .order_by(ScientificManifestChunk.ordinal)
        .limit(513)
    ).all()
    chunks = tuple(
        RetainedChunkReference(
            ordinal=chunk.ordinal,
            blob_id=blob.id,
            storage_key=blob.storage_key,
            sha256=blob.sha256,
            byte_length=blob.byte_length,
            record_count=chunk.record_count,
            kind=chunk.kind,
        )
        for chunk, blob in chunk_rows
    )
    rows = list(
        db.scalars(
            select(ScientificManifestSource)
            .where(
                ScientificManifestSource.manifest_id == manifest.id,
                ScientificManifestSource.workspace_id == workspace_id,
            )
            .order_by(ScientificManifestSource.data_source_id, ScientificManifestSource.role)
            .limit(1025)
        )
    )
    sources = tuple(
        RetainedSourceReference(
            **{key: getattr(source, key) for key in RetainedSourceReference.model_fields}
        )
        for source in rows
    )
    if (
        len(chunks) != manifest.chunk_count
        or len(sources) != manifest.source_count
        or [item.ordinal for item in chunks] != list(range(len(chunks)))
        or sum(item.byte_length for item in chunks) != manifest.chunk_bytes
        or context.selected_count != manifest.observed_count
        or sum(item.record_count for item in chunks if item.kind == "observations")
        != manifest.observed_count
        or context.workspace_id != workspace_id
        or context.run_id != manifest.run_id
    ):
        raise RetainedStorageError("retained_manifest_graph_mismatch")
    if _root_digest(context, chunks, sources) != manifest.root_sha256:
        raise RetainedStorageError("retained_manifest_digest_mismatch")
    return context, chunks, sources


def _chunk_records(storage_root, reference, checkpoint):
    payload = read_retained_chunk(
        storage_root,
        reference.storage_key,
        reference.sha256,
        checkpoint=checkpoint,
    )
    if (
        len(payload) != reference.byte_length
        or hashlib.sha256(payload).hexdigest() != reference.sha256
    ):
        raise RetainedStorageError("retained_digest_mismatch")
    if not payload.endswith(b"\n"):
        raise RetainedStorageError("retained_chunk_encoding")
    count = 0
    for line in payload.split(b"\n")[:-1]:
        checkpoint()
        model = RetainedObservation if reference.kind == "observations" else RetainedProvenance
        try:
            record = model.model_validate_json(line)
        except ValidationError:
            raise RetainedStorageError("retained_record_encoding") from None
        if canonical_retained_bytes(record) != line:
            raise RetainedStorageError("retained_chunk_encoding")
        count += 1
        yield record
    if count != reference.record_count:
        raise RetainedStorageError("retained_chunk_record_count")


def replay_retained_scalar(
    bind: Engine,
    actor: Principal,
    execution_id: UUID,
    *,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> RetainedScalarResult:
    """Recompute retained evidence without reading live observations, units or windows."""
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as db:
        assert_live_workspace_authority(db, actor, "viewer")
        context, chunks, sources = _load_retained_execution(db, workspace_id, execution_id)
    if (
        context.runtime_python != platform.python_version()
        or context.runtime_implementation != platform.python_implementation()
        or context.resolver_implementation_digest != RESOLVER_IMPLEMENTATION_DIGEST
        or context.result.implementation_digest
        != METHOD_REGISTRY[context.spec.calculation.method].implementation_digest
    ):
        raise RetainedStorageError("retained_implementation_unavailable")
    paths = tuple(storage_root / item.storage_key for item in (*chunks, *sources))
    with retained_file_exclusion(storage_root, paths):
        for item in (*sources, *chunks):
            proof = verify_retained_file(
                storage_root, item.storage_key, item.sha256, checkpoint=checkpoint
            )
            if proof.byte_length != item.byte_length:
                raise RetainedStorageError("retained_file_size_mismatch")
        counts = Counter()
        selected = 0

        def observations():
            nonlocal selected
            for chunk in chunks:
                for record in _chunk_records(storage_root, chunk, checkpoint):
                    if isinstance(record, RetainedObservation):
                        selected += 1
                        if record.exclusion:
                            counts[record.exclusion] += 1
                        else:
                            yield _observation(record)

        records = observations()
        result = RetainedScalarResult.from_result(
            evaluate(
                context.spec,
                _input(
                    context.run_id,
                    context.spec,
                    context.acquisition,
                    context.acquisition_reason,
                    context.output_unit_reason,
                    context.window,
                    records,
                ),
            )
        )
        for _ in records:
            pass
        if (
            result != context.result
            or selected != context.selected_count
            or dict(counts) != context.resolver_exclusions
        ):
            raise RetainedStorageError("retained_replay_mismatch")
    with storage_transaction(bind) as db:
        assert_live_workspace_authority(db, actor, "viewer")
    return result
