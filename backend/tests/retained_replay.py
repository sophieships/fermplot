"""Replay retained input evidence for tests and the restore rehearsal."""

from __future__ import annotations

import json
import platform
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Engine, select

from app.core.authorization import (
    active_workspace,
    assert_live_workspace_authority,
    workspace_not_found,
)
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestAcquisition,
    ScientificManifestChunk,
    ScientificManifestSource,
)
from app.schemas.auth import Principal
from app.schemas.retained_balance import BalanceManifestContext
from app.schemas.retained_inputs import (
    RetainedChunkReference,
    RetainedManifestContext,
    RetainedObservation,
    RetainedProvenance,
    RetainedScalarResult,
    RetainedSourceReference,
)
from app.services.retained_balance import BALANCE_RESOLVER_IMPLEMENTATION_DIGEST
from app.services.retained_balance_observations import balance_input, balance_observation
from app.services.retained_execution import RESOLVER_IMPLEMENTATION_DIGEST
from app.services.retained_input_files import (
    CHUNK_FORMAT_VERSION,
    read_retained_chunk,
    verify_retained_file,
)
from app.services.retained_publication import _root_digest
from app.services.retained_records import _input, _observation
from app.services.retained_run_facts import evaluate_retained_balance
from app.services.retained_storage import (
    RetainedStorageError,
    retained_file_exclusion,
    storage_transaction,
)
from app.services.scientific_methods import METHOD_REGISTRY, evaluate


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
        raise workspace_not_found()
    return _load_retained_graph(db, workspace_id, row.input_manifest_id)


def _load_retained_graph(db, workspace_id, manifest_id):
    manifest = db.scalar(
        select(ScientificInputManifest).where(
            ScientificInputManifest.id == manifest_id,
            ScientificInputManifest.workspace_id == workspace_id,
        )
    )
    if manifest is None:
        raise RetainedStorageError("retained_manifest_missing")
    try:
        model = BalanceManifestContext if manifest.schema_version == 2 else RetainedManifestContext
        context = model.model_validate_json(json.dumps(manifest.context))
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
    formats = tuple(blob.format_version for _chunk, blob in chunk_rows)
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
    if isinstance(context, BalanceManifestContext):
        pins = dict(
            db.execute(
                select(
                    ScientificManifestAcquisition.input_key,
                    ScientificManifestAcquisition.acquisition_id,
                ).where(ScientificManifestAcquisition.manifest_id == manifest.id)
            )
            .tuples()
            .all()
        )
        if pins != {
            key: info.acquisition.id for key, info in context.inputs.items() if info.acquisition
        }:
            raise RetainedStorageError("retained_manifest_graph_mismatch")
    return context, chunks, sources, formats


def _chunk_records(storage_root, reference, checkpoint, format_version=CHUNK_FORMAT_VERSION):
    payload = read_retained_chunk(
        storage_root,
        reference.storage_key,
        reference.sha256,
        format_version,
        checkpoint=checkpoint,
    )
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
        if canonical_bytes(record.model_dump(mode="json"), ASCII_COMPACT_FINITE) != line:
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
        context, chunks, sources, formats = _load_retained_execution(db, workspace_id, execution_id)
    assert isinstance(context, RetainedManifestContext)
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
            for chunk, format_version in zip(chunks, formats, strict=True):
                for record in _chunk_records(storage_root, chunk, checkpoint, format_version):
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


def replay_retained_balance(
    bind: Engine,
    actor: Principal,
    manifest_id: UUID,
    *,
    storage_root: Path,
    checkpoint: Callable[[], None],
):
    """Evaluate a balance from its authenticated snapshot and input chunks."""
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as db:
        assert_live_workspace_authority(db, actor, "viewer")
        context, chunks, sources, formats = _load_retained_graph(db, workspace_id, manifest_id)
    if (
        not isinstance(context, BalanceManifestContext)
        or context.resolver_implementation_digest != BALANCE_RESOLVER_IMPLEMENTATION_DIGEST
        or context.runtime_python != platform.python_version()
        or context.runtime_implementation != platform.python_implementation()
    ):
        raise RetainedStorageError("retained_implementation_unavailable")
    counts = {key: Counter() for key in context.inputs}
    selected = Counter()
    observations = {key: [] for key in context.inputs}
    paths = tuple(storage_root / item.storage_key for item in (*chunks, *sources))
    with retained_file_exclusion(storage_root, paths):
        for item in (*sources, *chunks):
            proof = verify_retained_file(
                storage_root, item.storage_key, item.sha256, checkpoint=checkpoint
            )
            if proof.byte_length != item.byte_length:
                raise RetainedStorageError("retained_file_size_mismatch")
        for chunk, version in zip(chunks, formats, strict=True):
            for record in _chunk_records(storage_root, chunk, checkpoint, version):
                if not isinstance(record, RetainedObservation):
                    continue
                key = record.input_key
                if key not in observations:
                    raise RetainedStorageError("retained_replay_mismatch")
                selected[key] += 1
                if record.exclusion:
                    counts[key][record.exclusion] += 1
                else:
                    observations[key].append(balance_observation(record))
    if any(
        selected[key] != info.selected_count or dict(counts[key]) != info.resolver_exclusions
        for key, info in context.inputs.items()
    ):
        raise RetainedStorageError("retained_replay_mismatch")
    with storage_transaction(bind) as db:
        assert_live_workspace_authority(db, actor, "viewer")
    return (
        context,
        {key: balance_input(context, key, records) for key, records in observations.items()},
        evaluate_retained_balance(context, observations),
    )
