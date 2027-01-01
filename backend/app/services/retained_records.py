"""Source verification, provenance records, and retained evaluator inputs."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.auth import workspace_not_found
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.core.layout_profile import NONDETECTS
from app.models.domain import Acquisition, CurationAction, DataSource, MetricMapping, UploadedFile
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedObservation,
    RetainedProvenance,
    RetainedWindow,
    ScalarCensoringBounds,
)
from app.schemas.scientific_specs import ScientificSpecV1, evaluator_input_basis
from app.schemas.series import AcquisitionRead
from app.services.retained_assays import AssayInputs
from app.services.retained_channels import ChannelInputs
from app.services.retained_input_files import (
    MAX_CHUNK_BYTES,
    RetainedFile,
    retained_relative_key,
    verify_retained_file,
)
from app.services.retained_publication import _ChunkWriter
from app.services.retained_snapshot import bounded_json
from app.services.retained_storage import RetainedStorageError, retained_file_exclusion
from app.services.scientific_eligibility import RESULT_CENSORED
from app.services.scientific_methods import (
    NonDetect,
    Observation,
    ReasonCode,
    ResolvedAcquisition,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unread,
    Unresolved,
    selection_bounds,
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
        uploaded_id = UUID(uploaded_file_id) if uploaded_file_id is not None else None
        uploaded = (
            _bounded_facts(db, UploadedFile, uploaded_id, UploadedFile.workspace_id == workspace_id)
            if uploaded_id is not None
            else None
        )
        facts: dict[str, JsonValue] = {
            "source": source,
            "uploaded_file": uploaded,
            "retained_state": "verified",
        }
        artifacts: list[tuple[_RetainedSourceRole, str, str]] = []
        if (
            uploaded is None
            or uploaded["file_path"] in (None, "")
            or source["checksum"] in (None, "")
        ):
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
            has_truth_path = truth_path is not None and bool(truth_path)
            has_truth_digest = truth_digest is not None and bool(truth_digest)
            if has_truth_path and has_truth_digest:
                artifacts.append(("synthetic_truth", truth_path, truth_digest))
            elif has_truth_path or has_truth_digest:
                facts["retained_state"] = "retained_source_unavailable"
                artifacts = []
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
                    assert isinstance(facts, dict)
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
        if output_unit_reason is not None
        else evaluator_input_basis(spec).unit_id,
        values_dimensionless=(
            evaluator_input_basis(spec).dimensionless and output_unit_reason is None
        ),
        observations=observations,
        window_instance=resolved_window_instance(window),
    )


def resolved_window_instance(
    window: RetainedWindow,
) -> ResolvedInterval | ResolvedEventInstant | Unresolved | None:
    """Give the evaluator the retained coordinates and bound identities."""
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
        case RetainedWindow(
            kind="event_span",
            start_hours=float() as start,
            end_hours=float() as end,
            evidence={
                "start": {"instance_id": str() as start_id},
                "end": {"instance_id": str() as end_id},
            },
        ):
            return ResolvedInterval(None, start, end, (UUID(start_id), UUID(end_id)))
    raise ValueError(f"a {window.kind} window lacks its resolved coordinates")


def _observation(record: RetainedObservation) -> Observation:
    origin, output = record.origin, record.output_value or record.censoring_limit
    if origin is None or output is None:
        raise ValueError("an admitted observation needs its origin and output value")
    acquisition_id = record.acquisition_id
    if acquisition_id is None:
        raise ValueError("an admitted observation needs its acquisition_id")
    native = record.evaluation_time_hours.decode()
    observation: type[Observation] = Observation
    if record.value_text is not None and record.value_text.strip().casefold() in NONDETECTS:
        observation = NonDetect
    elif (
        output.kind in {"null", "nan"}
        and not record.censoring
        and (record.assay_result_id is None or record.value_text is not None)
    ):
        observation = Unread
    return observation(
        origin_id=canonical_bytes(origin.model_dump(mode="json"), ASCII_COMPACT_FINITE).decode(),
        acquisition_id=acquisition_id,
        quality=record.quality,
        value=output.decode(),
        censoring=record.censoring,
        titer_partner=record.titer_partner,
        time_hours=native if native is not None and math.isfinite(native) else None,
    )


@dataclass(slots=True)
class _DirectionalLimits:
    count: int = 0
    bound: float | None = None

    def add(self, limit: float | None, extreme: Callable[[float, float], float]) -> None:
        if not self.count:
            self.bound = limit
        elif self.bound is not None:
            self.bound = None if limit is None else extreme(self.bound, limit)
        self.count += 1


class ScalarObservationStream:
    """Account for resolver exclusions and selected censoring during scalar evaluation."""

    def __init__(
        self, spec: ScientificSpecV1, window: RetainedWindow, *, endpoints_only: bool = False
    ) -> None:
        self._endpoints_only = endpoints_only
        self.selected_count = 0
        self.exclusions: Counter[ResolverReason] = Counter()
        self._evaluate_limits = spec.calculation.method in {"last:v1", "event_value:v1", "rate:v1"}
        self._assays = spec.input.source_kind == "assay_results"
        self._quality = spec.selection.quality
        self.bounds = selection_bounds(spec, resolved_window_instance(window))
        self._left = _DirectionalLimits()
        self._right = _DirectionalLimits()

    def observations(
        self,
        records: Iterable[RetainedObservation],
        *,
        limit: int,
        writer: _ChunkWriter | None = None,
    ) -> Iterator[Observation]:
        """Keep excluded observations out of the reducer and retain their evidence."""
        for record in records:
            self.selected_count += 1
            if self.selected_count > limit:
                raise RetainedStorageError("retained_observation_limit")
            if writer is not None:
                writer.append(record)
            if record.exclusion == RESULT_CENSORED:
                self._add_censored(record)
                if self._evaluate_limits:
                    yield _observation(record)
                    continue
            if record.exclusion is None:
                observation = _observation(record)
                if isinstance(observation, NonDetect) and self._assays:
                    self._add_censored(record, unknown=True)
                yield observation
            else:
                self.exclusions[record.exclusion] += 1

    def _add_censored(self, record: RetainedObservation, *, unknown: bool = False) -> None:
        if record.quality not in self._quality:
            return
        time = record.evaluation_time_hours.decode()
        if self.bounds is not None and (
            time is None
            or not math.isfinite(time)
            or not self.bounds[0] <= time <= self.bounds[1]
            or (self._endpoints_only and time not in self.bounds)
        ):
            return
        if unknown:
            self._left.add(None, max)
            return
        if record.censoring is None or record.censoring_limit is None:
            raise RetainedStorageError("retained_censoring_missing")
        number = record.censoring_limit
        limit = number.decode() if number.kind == "finite" else None
        if record.censoring == "left":
            self._left.add(limit, max)
        else:
            self._right.add(limit, min)

    def censoring_bounds(self) -> ScalarCensoringBounds | None:
        """Return selected counts and bounds for a scalar assay input."""
        if not self._assays:
            return None
        return ScalarCensoringBounds(
            left_count=self._left.count,
            largest_left_limit=self._left.bound,
            right_count=self._right.count,
            smallest_right_limit=self._right.bound,
        )
