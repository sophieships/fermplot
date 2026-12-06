"""Retained scalar preparation and atomic publication."""

from __future__ import annotations

import json
import math
import platform
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Literal, Protocol, cast
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import ColumnElement, Connection, Engine, func, null, or_, select, text
from sqlalchemy.orm import Session, SessionTransaction

from app.core.authorization import (
    active_workspace,
    assert_live_response_authority,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.capabilities import require_capability_enabled
from app.core.clock import clock_time
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes, canonical_digest
from app.core.release import running_release
from app.db.transaction_budget import transaction_budget
from app.models.domain import (
    Acquisition,
    AnalysisResult,
    AnalysisRun,
    AnalysisRunStatus,
    AuditAction,
    CurationAction,
    DataSource,
    MetricMapping,
    RetainedStorageCapacity,
    Run,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    ScientificStorageBudget,
    ScientificStorageReservation,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.catalogue_readiness import PilotCataloguePlan, RateApproval
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedChunkReference,
    RetainedManifestContext,
    RetainedObservation,
    RetainedPlanIdentity,
    RetainedProvenance,
    RetainedRateContext,
    RetainedScalarResult,
    RetainedSourceReference,
    RetainedWindow,
    ScalarSnapshotContext,
    ScalarSourceEvidence,
)
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.schemas.series import AcquisitionRead
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import AnalysisWarning, AnalysisWarningCode
from app.services.pilot_catalogue_plans import plan_admission_refusal
from app.services.retained_channels import ChannelInputs
from app.services.retained_input_files import (
    MAX_CHUNK_BYTES,
    MAX_CHUNKS,
    RetainedFile,
    assert_retained_file_unchanged,
    retained_relative_key,
    store_scientific_chunk,
    verify_retained_file,
)
from app.services.retained_reservation import ScalarReservation, retained_bytes
from app.services.retained_snapshot import (
    MAX_CONTEXT_BYTES,
    AssayInputs,
    RecordContext,
    bounded_json,
    catalogue,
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
)
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    unit_evidence_fingerprints,
)
from app.services.scientific_methods import (
    Observation,
    ReasonCode,
    ResolvedAcquisition,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
    evaluate,
    version_digest,
)
from app.services.scientific_rate_units import log_chain_compatible, matching_rate_approval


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
# The smallest observation the schema accepts encodes to more bytes than this, so the
# chunk ceiling refuses any input of more observations and the count can refuse it first.
LEAST_OBSERVATION_BYTES = 700
CHUNKED_OBSERVATIONS = MAX_CHUNKS * (MAX_CHUNK_BYTES // LEAST_OBSERVATION_BYTES)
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
    scalar: RetainedScalarResult
    resolver_implementation_digest: str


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


RESOLVER_VERSION = 10
RESOLVER_IMPLEMENTATION_DIGEST = version_digest("resolver", RESOLVER_VERSION)


def _root_digest(
    context: RetainedManifestContext,
    chunks: Sequence[RetainedChunkReference],
    sources: Sequence[RetainedSourceReference],
) -> str:
    return canonical_digest(
        {
            "schema_version": 1,
            "context": context.model_dump(mode="json"),
            "chunks": [item.model_dump(mode="json") for item in chunks],
            "sources": [item.model_dump(mode="json") for item in sources],
        },
        ASCII_COMPACT_FINITE,
    )


def _bounded_facts(
    db: Session,
    model: type[DataSource | UploadedFile],
    identity: UUID,
    *scope: ColumnElement[bool],
) -> dict[str, JsonValue] | None:
    value, size = bounded_json(func.to_jsonb(model.__table__.table_valued()))
    row = db.execute(select(value, size).where(model.id == identity, *scope)).first()
    if row is None:
        return None
    if row[1] > MAX_CHUNK_BYTES:
        raise RetainedStorageError("retained_record_limit")
    return cast(dict[str, JsonValue], row[0])


type _RetainedSourceRole = Literal["original_upload", "synthetic_truth"]


@dataclass(frozen=True, slots=True)
class _VerifiedSource:
    """One selected source's recorded facts and the artifact proofs that verified it."""

    data_source_id: UUID
    uploaded_file_id: UUID | None
    facts: dict[str, JsonValue]
    artifacts: tuple[tuple[_RetainedSourceRole, str, RetainedFile], ...]

    @property
    def available(self) -> bool:
        """Whether every declared artifact of this source was found and matched its digest."""
        return self.facts["retained_state"] == "verified"


def _verified_sources(
    db: Session,
    identities: Sequence[UUID],
    workspace_id: UUID,
    run_id: UUID,
    *,
    storage_root: Path,
    checkpoint: Callable[[], None],
) -> Iterator[_VerifiedSource]:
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
            raise workspace_not_found()
        uploaded_file_id = cast(str | None, source["uploaded_file_id"])
        uploaded_id = UUID(uploaded_file_id) if uploaded_file_id else None
        uploaded = (
            _bounded_facts(db, UploadedFile, uploaded_id, UploadedFile.workspace_id == workspace_id)
            if uploaded_id
            else None
        )
        facts: dict[str, JsonValue] = {
            "source": source,
            "uploaded_file": uploaded,
            "retained_state": "verified",
        }
        artifacts: list[tuple[_RetainedSourceRole, str, str]] = []
        if not uploaded or not uploaded["file_path"] or not source["checksum"]:
            facts["retained_state"] = "retained_source_unavailable"
        else:
            artifacts.append(
                (
                    "original_upload",
                    cast(str, uploaded["file_path"]),
                    cast(str, source["checksum"]),
                )
            )
            metadata = cast(dict[str, JsonValue], uploaded.get("upload_metadata") or {})
            manifest = cast(dict[str, JsonValue], metadata.get("manifest") or {})
            truth_path = cast(str | None, metadata.get("synthetic_truth_path"))
            truth_digest = cast(str | None, manifest.get("truth_sha256"))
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


type _ProvenanceScope = tuple[
    type[Acquisition | MetricMapping | CurationAction],
    ColumnElement[bool],
    Literal["acquisition", "normalization_mapping", "curation"],
]


def _provenance_scopes(
    inputs: ChannelInputs | AssayInputs,
    workspace_id: UUID,
    run_id: UUID,
    source_ids: Sequence[UUID],
) -> list[_ProvenanceScope]:
    scopes: list[_ProvenanceScope] = [
        (
            Acquisition,
            Acquisition.id.in_(inputs.acquisition_ids())
            & (Acquisition.workspace_id == workspace_id)
            & (Acquisition.run_id == run_id),
            "acquisition",
        ),
        (
            MetricMapping,
            MetricMapping.id.in_(inputs.mapping_ids())
            & MetricMapping.data_source_id.in_(source_ids),
            "normalization_mapping",
        ),
    ]
    if source_ids:
        scopes.append(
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
                    ],
                ),
                "curation",
            )
        )
    return scopes


def _provenance(
    db: Session,
    scopes: Sequence[_ProvenanceScope],
    writer: _ChunkWriter | None,
    checkpoint: Callable[[], None],
) -> None:
    for model, condition, category in scopes:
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
    if acquisition is not None:
        acquisition_slot = ResolvedAcquisition(acquisition.id)
    elif acquisition_reason is not None:
        acquisition_slot = Unresolved(acquisition_reason)
    else:
        raise ValueError("an unselected acquisition needs its reason")
    return RunEvaluationInput(
        run_id=run_id,
        acquisition=acquisition_slot,
        values_unit_id=Unresolved(output_unit_reason)
        if output_unit_reason
        else evaluator_input_basis(spec).unit_id,
        values_dimensionless=(
            evaluator_input_basis(spec).dimensionless and output_unit_reason is None
        ),
        observations=observations,
        window_instance=_window_instance(window),
    )


def _window_instance(
    window: RetainedWindow,
) -> ResolvedInterval | ResolvedEventInstant | Unresolved | None:
    match window:
        case RetainedWindow(kind="all" | "interval"):
            return None
        case RetainedWindow(kind="unresolved", reason=ReasonCode() as reason):
            return Unresolved(reason)
        case RetainedWindow(
            kind="phase",
            instance_id=UUID() as phase_id,
            start_hours=float() as start,
            end_hours=float() as end,
        ):
            return ResolvedInterval(phase_id, start, end)
        case RetainedWindow(
            kind="event", instance_id=UUID() as event_id, event_hours=float() as hours
        ):
            return ResolvedEventInstant(event_id, hours)
    raise ValueError(f"a {window.kind} window lacks its resolved coordinates")


def _observation(record: RetainedObservation) -> Observation:
    origin, output = record.origin, record.output_value
    if origin is None or output is None:
        raise ValueError("an admitted observation needs its origin and output value")
    native = record.evaluation_time_hours.decode()
    return Observation(
        origin_id=canonical_bytes(origin.model_dump(mode="json"), ASCII_COMPACT_FINITE).decode(),
        acquisition_id=record.acquisition_id,
        quality=record.quality,
        value=output.decode(),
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
def _scientific_snapshot(
    bind: Engine,
    guard: PreparationGuard,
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
        provenance = _provenance_scopes(inputs, workspace_id, run_id, identities)
        writer.reserve(
            retained_bytes(db, inputs.retained_size(), workspace_id, run_id, identities, provenance)
        )
    evidence, references, proofs, unavailable, source_ids = [], [], [], set(), []
    for source in _verified_sources(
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
    _provenance(
        db, _provenance_scopes(inputs, workspace_id, run_id, source_ids), writer, checkpoint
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
    attempt_guard: AttemptGuard,
    *,
    catalogue_plan: PilotCataloguePlan,
    storage_root: Path,
) -> PreparedScalarExecution:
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

    writer = _ChunkWriter(bind, actor, reservation, storage_root, checkpoint)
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


def publish_retained_scalar(
    db: Session,
    publication: RetainedPublication,
    attempt_guard: AttemptGuard,
    *,
    audit: AuditContext,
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
    return PublishedScalarExecution(
        execution_id=prepared.execution_id,
        result_id=prepared.result_id,
        manifest_id=manifest.id,
        run_revision=context.run_revision,
        catalog_fingerprint=context.catalogue_fingerprint,
        catalog_epoch=context.catalogue_epoch,
        generation_matches=str(revision) == context.run_revision,
        scalar=context.result,
        resolver_implementation_digest=context.resolver_implementation_digest,
    )
