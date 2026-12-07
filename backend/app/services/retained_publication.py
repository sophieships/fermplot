"""Retained scalar chunk writing and atomic publication."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy import Connection, Engine, null, select
from sqlalchemy.orm import Session, SessionTransaction

from app.core.authorization import (
    active_workspace,
    assert_live_response_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.clock import clock_time
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes, canonical_digest
from app.core.release import running_release
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AnalysisRunStatus,
    AuditAction,
    DataSource,
    RetainedStorageCapacity,
    Run,
    ScientificInputManifest,
    ScientificManifestAcquisition,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.retained_balance import BalanceManifestContext
from app.schemas.retained_balance_results import RetainedResponseResult
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedChunkReference,
    RetainedManifestContext,
    RetainedObservation,
    RetainedProvenance,
    RetainedSourceReference,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import AnalysisWarning, AnalysisWarningCode
from app.services.response_input_digests import (
    ResponseCatalogue,
    ResponseInputDigests,
    plan_approval_digest,
)
from app.services.retained_balance_projection import retain_balance_result
from app.services.retained_input_files import (
    MAX_CHUNK_BYTES,
    MAX_CHUNKS,
    RetainedFile,
    assert_retained_file_unchanged,
    store_scientific_chunk,
)
from app.services.retained_reservation import ScalarReservation
from app.services.retained_storage import RetainedStorageError, lock_scientific_reservation
from app.services.scientific_balance_results import BalanceResult
from app.services.scientific_catalog import fence_catalog_epoch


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
class PreparedBalanceManifest:
    """A frozen balance and its verified files, ready for atomic publication."""

    manifest_id: UUID
    context: BalanceManifestContext
    chunks: tuple[RetainedChunkReference, ...]
    sources: tuple[RetainedSourceReference, ...]
    file_proofs: tuple[RetainedFile, ...]
    root_sha256: str
    acquisitions: tuple[ScientificManifestAcquisition, ...]
    result: BalanceResult
    execution_id: UUID
    result_id: UUID
    input_digests: ResponseInputDigests


@dataclass(frozen=True, slots=True)
class PublishedRetainedExecution:
    """Published history identity and the generation against which it was computed."""

    execution_id: UUID
    result_id: UUID
    manifest_id: UUID
    run_revision: str
    catalog_fingerprint: str
    catalog_epoch: int
    generation_matches: bool
    scalar: RetainedResponseResult
    resolver_implementation_digest: str
    input_digests: ResponseInputDigests


@dataclass(frozen=True, slots=True)
class RetainedPublication:
    """Private accounting and authority locks bound to exactly one active transaction."""

    db: Session
    transaction: SessionTransaction
    actor: Principal
    prepared: PreparedScalarExecution | PreparedBalanceManifest
    storage_root: Path
    capacity: RetainedStorageCapacity
    budget: ScientificStorageBudget
    reservation: ScientificStorageReservation


class _ChunkWriter:
    def __init__(
        self,
        bind: Engine,
        actor: Principal,
        reservation: ScalarReservation,
        storage_root: Path,
        checkpoint: Callable[[], None],
    ) -> None:
        self.bind, self.actor, self.reservation = bind, actor, reservation
        self.storage_root, self.checkpoint = storage_root, checkpoint
        self.chunks: list[RetainedChunkReference] = []
        self.proofs: list[RetainedFile] = []
        self.buffer = bytearray()
        self.count = 0
        self.kind: Literal["observations", "provenance"] | None = None

    def append(self, record: RetainedObservation | RetainedProvenance) -> int:
        kind = "observations" if isinstance(record, RetainedObservation) else "provenance"
        encoded = canonical_bytes(record.model_dump(mode="json"), ASCII_COMPACT_FINITE) + b"\n"
        if len(encoded) > MAX_CHUNK_BYTES:
            raise RetainedStorageError("retained_record_limit")
        if self.kind != kind or len(self.buffer) + len(encoded) > MAX_CHUNK_BYTES:
            self.flush()
        if len(self.chunks) >= MAX_CHUNKS:
            raise RetainedStorageError("retained_chunk_limit")
        self.kind = kind
        self.buffer.extend(encoded)
        self.count += 1
        return len(self.chunks)

    def reserve(self, estimated_bytes: int) -> None:
        self.reservation.reserve(
            self.bind, self.actor, estimated_bytes, storage_root=self.storage_root
        )

    def flush(self) -> None:
        if self.kind is None or not self.buffer:
            return
        self.checkpoint()
        blob_id, proof = store_scientific_chunk(
            self.bind,
            self.actor,
            self.reservation.held,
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


def _root_digest(
    context: RetainedManifestContext | BalanceManifestContext,
    chunks: Sequence[RetainedChunkReference],
    sources: Sequence[RetainedSourceReference],
) -> str:
    return canonical_digest(
        {
            "schema_version": 2 if isinstance(context, BalanceManifestContext) else 1,
            "context": context.model_dump(mode="json"),
            "chunks": [item.model_dump(mode="json") for item in chunks],
            "sources": [item.model_dump(mode="json") for item in sources],
        },
        ASCII_COMPACT_FINITE,
    )


def begin_retained_publication(
    db: Session,
    actor: Principal,
    prepared: PreparedScalarExecution | PreparedBalanceManifest,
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
        raise workspace_not_found()
    if prepared.root_sha256 != _root_digest(prepared.context, prepared.chunks, prepared.sources):
        raise RetainedStorageError("retained_manifest_digest_mismatch")
    assert_live_response_authority(db, actor)
    capacity, budget, reservation = lock_scientific_reservation(
        db, workspace_id, prepared.context.reservation_id, storage_root=storage_root
    )
    return RetainedPublication(
        db, transaction, actor, prepared, storage_root, capacity, budget, reservation
    )


def resolver_exclusion_warnings(counts: Mapping[ResolverReason, int]) -> list[AnalysisWarning]:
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


def publish_retained_execution(
    db: Session,
    publication: RetainedPublication,
    attempt_guard: AttemptGuard,
    *,
    audit: AuditContext,
) -> PublishedRetainedExecution:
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
    sources = {
        source_id: checksum
        for source_id, checksum in db.execute(
            select(DataSource.id, DataSource.checksum)
            .where(
                DataSource.id.in_(source_ids),
                DataSource.workspace_id == workspace_id,
                DataSource.run_id == context.run_id,
            )
            .order_by(DataSource.id)
            .with_for_update(read=True)
        )
    }
    uploads = {
        upload_id: file_path
        for upload_id, file_path in db.execute(
            select(UploadedFile.id, UploadedFile.file_path)
            .where(
                UploadedFile.id.in_(upload_ids),
                UploadedFile.workspace_id == workspace_id,
            )
            .order_by(UploadedFile.id)
            .with_for_update(read=True)
        )
    }
    if len(sources) != len(source_ids) or len(uploads) != len(upload_ids):
        raise workspace_not_found()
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
        raise workspace_not_found()
    attempt_guard.fence_publication(db)
    if isinstance(prepared, PreparedScalarExecution):
        scalar_context = prepared.context
        approval = scalar_context.plan.consumed_approval
        input_digests = ResponseInputDigests(
            catalogue=ResponseCatalogue.load(db).digest(scalar_context.spec, approval),
            approval=plan_approval_digest(
                scalar_context.spec,
                approval if isinstance(approval, PilotMetricApproval) else None,
                scalar_context.rate.relation if scalar_context.rate is not None else None,
            ),
        )
        scalar = scalar_context.result
        acquisition_id = scalar_context.acquisition.id if scalar_context.acquisition else None
        metric_id = scalar_context.spec.input.metric_id
        warnings = resolver_exclusion_warnings(scalar_context.resolver_exclusions)
    else:
        input_digests = prepared.input_digests
        scalar = retain_balance_result(prepared.result)
        acquisition_id = metric_id = None
        warnings = []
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
        acquisition_id=acquisition_id,
        schema_version=2 if isinstance(context, BalanceManifestContext) else 1,
        root_sha256=prepared.root_sha256,
        context=context.model_dump(mode="json"),
        observed_count=context.selected_count,
        chunk_count=len(prepared.chunks),
        chunk_bytes=sum(item.byte_length for item in prepared.chunks),
        source_count=len(prepared.sources),
    )
    db.add(manifest)
    db.flush()
    if not isinstance(prepared, PreparedScalarExecution):
        db.add_all(prepared.acquisitions)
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
            quality_filter=list(context.spec.selection.quality),
            status=AnalysisRunStatus.COMPLETED,
            created_by=actor.display_name,
            release=running_release(),
        )
    )
    db.flush()
    db.add(
        AnalysisResult(
            id=prepared.result_id,
            analysis_run_id=prepared.execution_id,
            result_type="scientific_scalar",
            measurement_type_id=metric_id,
            scalar_outputs=scalar.model_dump(mode="json"),
            window_outputs=null(),
            warnings=warnings,
            catalogue_digest=input_digests.catalogue,
            plan_approval_digest=input_digests.approval,
        )
    )
    remaining = publication.reservation.remaining_bytes
    publication.capacity.reserved_bytes -= remaining
    publication.budget.reserved_bytes -= remaining
    publication.reservation.remaining_bytes = 0
    publication.reservation.state = "published"
    publication.reservation.finished_at = clock_time()
    db.flush()
    log_event(
        db,
        ctx=audit,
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
    return PublishedRetainedExecution(
        execution_id=prepared.execution_id,
        result_id=prepared.result_id,
        manifest_id=manifest.id,
        run_revision=context.run_revision,
        catalog_fingerprint=context.catalogue_fingerprint,
        catalog_epoch=context.catalogue_epoch,
        generation_matches=str(revision) == context.run_revision,
        scalar=scalar,
        resolver_implementation_digest=context.resolver_implementation_digest,
        input_digests=input_digests,
    )
