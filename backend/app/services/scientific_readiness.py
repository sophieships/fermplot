"""Workspace historical-unit inventory and bounded, revalidated operator decisions."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from app.core.ingestion_status import INGESTION_ACTIVE
from app.core.digests import ASCII_COMPACT_FINITE, Sha256Stream, canonical_digest, sha256_hex
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AuditAction,
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UnitAlias,
    TargetType,
    UploadedFile,
    Workspace,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan, PilotMetricApproval
from app.schemas.scientific_readiness import ObservationReadiness, ReadinessBatch
from app.services.scientific_rate_units import load_rate_units
from app.services.catalogue_readiness import validate_pilot_catalogue
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.channel_cells import point_reviews, reported_values
from app.services.channel_fetch import StoredChannel, fetch_stored_channels
from app.services.channel_series import point_reasons
from app.services.measurement_channels import with_point_reviews
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import (
    MAPPING_UNCONFIRMED,
    REVIEW_KEY,
    assay_ineligibility_reason,
)
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import UnitResolver
from app.services.upload_storage import resolve_upload_path

BATCH_SIZE = 1000
ACQUISITION_PAGE = 50
SOURCE_BYTE_LIMIT = 256 * 1024 * 1024
_CHANNEL_EVIDENCE = (
    "id",
    "run_id",
    "data_source_id",
    "ingestion_job_id",
    "acquisition_id",
    "column_name",
    "time_source",
    "measurement_type_id",
    "measurement_type_version",
    "variable_display_name",
    "unit_symbol",
    "unit_id",
    "source_unit_id",
    "unit_resolution",
    "unit_evidence",
    "metric_mapping_id",
)


def _readiness_evidence_value(value):
    if isinstance(value, float) and not math.isfinite(value):
        return {"float": str(value)}
    if isinstance(value, bytes):
        return {"bytes_sha256": sha256_hex(value), "length": len(value)}
    if isinstance(value, (UUID, datetime)):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _readiness_evidence_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_readiness_evidence_value(item) for item in value]
    return value


def readiness_digest(value: object) -> str:
    """Hash complete private evidence while exposing only its content identity."""
    return canonical_digest(_readiness_evidence_value(value), ASCII_COMPACT_FINITE)


def _stored(row) -> dict | None:
    if row is None:
        return None
    return {attribute.key: getattr(row, attribute.key) for attribute in row.__mapper__.column_attrs}


def _identity(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


def _same_number(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return left == right or (math.isnan(left) and math.isnan(right))


@dataclass(frozen=True, eq=False)
class ChannelLineage:
    """One stored channel with the lineage and the reviews its points share.

    Attributes:
        stored: The channel row and its points.
        mapping: Column mapping the generation was normalized by.
        source: Source whose retained file holds the channel.
        uploaded: Retained file of the source.
        reasons: Unit-ineligibility reason of every point, None where admitted.
        reviews: The channel's unit reviews.
        review_of: Position in ``reviews`` of every point's review, -1 for none.
    """

    stored: StoredChannel
    mapping: MetricMapping | None
    source: DataSource
    uploaded: UploadedFile | None
    reasons: NDArray
    reviews: tuple[dict, ...]
    review_of: NDArray[np.intp]


@dataclass(frozen=True, eq=False)
class ReadinessRecord:
    """One scoped observation with its retained lineage and current unit admission."""

    run_id: UUID
    run_revision: int
    mapping: MetricMapping | None
    source: DataSource | None
    uploaded: UploadedFile | None
    acquisition: Acquisition | None
    unit_reason: str | None


@dataclass(frozen=True, eq=False)
class PointRecord(ReadinessRecord):
    """A measurement: the point at ``position`` of a stored channel."""

    lineage: ChannelLineage
    position: int

    @property
    def metric_id(self) -> UUID:
        """Return the metric the channel is stored under."""
        return self.lineage.stored.channel.measurement_type_id

    @property
    def unit_id(self) -> UUID | None:
        """Return the channel's stored unit."""
        return self.lineage.stored.channel.unit_id


@dataclass(frozen=True, eq=False)
class AssayRecord(ReadinessRecord):
    """An assay result."""

    assay: AssayResult

    @property
    def metric_id(self) -> UUID:
        """Return the metric the result is stored under."""
        return self.assay.measurement_type_id

    @property
    def unit_id(self) -> UUID | None:
        """Return the unit the source reported."""
        return self.assay.unit_id


class ReadinessInventory:
    """Classify a caller-owned coherent snapshot with bounded pages and source reads."""

    def __init__(
        self,
        db: Session,
        workspace_id: UUID,
        plan: PilotCataloguePlan,
        *,
        deadline: float,
    ):
        self.db = db
        self.workspace_id = workspace_id
        self.deadline = deadline
        if db.scalar(select(Workspace.id).where(Workspace.id == workspace_id)) is None:
            raise ValueError("Workspace not found")
        metrics = db.scalars(
            select(MeasurementType).order_by(MeasurementType.id).execution_options(populate_existing=True)
        ).all()
        units = db.scalars(
            select(Unit).order_by(Unit.id).execution_options(populate_existing=True)
        ).all()
        aliases = db.scalars(
            select(UnitAlias).order_by(UnitAlias.id).execution_options(populate_existing=True)
        ).all()
        report = validate_pilot_catalogue(plan, metrics, units, aliases,
                                      rate_units=load_rate_units(db))
        if not report["ready"]:
            raise ValueError(
                "The pilot catalog approval does not match a valid current catalog"
            )
        self.plan_digest = report["plan_digest"]
        self.catalogue_fingerprint = scientific_catalog_fingerprint(db)
        self.unit_fingerprints = unit_evidence_fingerprints(db)
        self.approvals = {approved.metric_id: approved for approved in plan.metrics}
        self.metrics = {metric.id: metric for metric in metrics}
        self.units = {unit.id: unit for unit in units}
        self.resolver = UnitResolver(
            units, [(alias.alias, self.units[alias.unit_id]) for alias in aliases]
        )
        self._source_cache: dict[UUID, str] = {}
        self._historical: tuple[UUID, NDArray[np.bool_]] | None = None

    def check_budget(self) -> None:
        """Check Python work between pages and file chunks, alongside SQL timeouts."""
        if monotonic() >= self.deadline:
            raise TimeoutError("Scientific readiness exceeded its operation deadline")

    def source_state(self, source: DataSource | None, uploaded: UploadedFile | None) -> str:
        """Verify retained bytes against their recorded checksum without revealing paths."""
        self.check_budget()
        if source is None:
            return "not_applicable"
        if source.id in self._source_cache:
            return self._source_cache[source.id]
        if uploaded is None or not uploaded.file_path:
            state = "missing"
        elif not source.checksum or not re.fullmatch(r"[0-9a-fA-F]{64}", source.checksum):
            state = "checksum_missing"
        else:
            try:
                path = resolve_upload_path(uploaded.file_path)
                size = path.stat().st_size
                if size > SOURCE_BYTE_LIMIT:
                    state = "source_too_large"
                else:
                    digest = Sha256Stream()
                    consumed = 0
                    with path.open("rb") as handle:
                        while chunk := handle.read(1024 * 1024):
                            self.check_budget()
                            consumed += len(chunk)
                            if consumed > SOURCE_BYTE_LIMIT:
                                raise ValueError("Source byte limit exceeded")
                            digest.update(chunk)
                    state = (
                        "verified"
                        if digest.hexdigest() == source.checksum.lower()
                        else "checksum_mismatch"
                    )
            except TimeoutError:
                raise
            except FileNotFoundError:
                state = "missing"
            except (OSError, ValueError):
                state = "unreadable"
        if len(self._source_cache) >= 256:
            self._source_cache.clear()
        self._source_cache[source.id] = state
        return state

    def stored_channels(
        self, run_id: UUID, acquisition_ids: Sequence[UUID]
    ) -> list[StoredChannel]:
        """Fetch a run's channel rows of the acquisitions as the database holds them now."""
        self.check_budget()
        # The fetch does not refresh a row this session already holds, and an apply must
        # reread its evidence under the locks it has just taken.
        for held in list(self.db.identity_map.values()):
            if isinstance(held, (MeasurementChannel, Acquisition)):
                self.db.expire(held)
        return fetch_stored_channels(
            self.db, self.workspace_id, run_ids=[run_id], acquisition_ids=acquisition_ids
        )

    def channel_lineage(self, channels: list[StoredChannel]) -> list[ChannelLineage]:
        """Join stored channels to their mapping, source, retained file and point reasons."""
        mappings = {
            mapping.id: mapping
            for mapping in self.db.scalars(
                select(MetricMapping)
                .where(
                    MetricMapping.id.in_(
                        {
                            stored.channel.metric_mapping_id
                            for stored in channels
                            if stored.channel.metric_mapping_id is not None
                        }
                    )
                )
                .execution_options(populate_existing=True)
            )
        }
        sources = {
            source.id: (source, uploaded)
            for source, uploaded in self.db.execute(
                select(DataSource, UploadedFile)
                .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
                .where(DataSource.id.in_({stored.channel.data_source_id for stored in channels}))
                .execution_options(populate_existing=True)
            )
        }
        lineage = []
        for stored in channels:
            reviews, review_of = point_reviews(stored)
            lineage.append(
                ChannelLineage(
                    stored,
                    mappings.get(stored.channel.metric_mapping_id),
                    *sources[stored.channel.data_source_id],
                    point_reasons(stored, self.unit_fingerprints),
                    reviews,
                    review_of,
                )
            )
        return lineage

    def _points(
        self, lineage: ChannelLineage, revision: int, positions
    ) -> Iterator[PointRecord]:
        channel = lineage.stored.channel
        for position in positions:
            yield PointRecord(
                channel.run_id,
                revision,
                lineage.mapping,
                lineage.source,
                lineage.uploaded,
                lineage.stored.acquisition,
                lineage.reasons[position],
                lineage,
                int(position),
            )

    def measurement_records(
        self, selected: list[ObservationReadiness] | None, run_id: UUID | None
    ) -> Iterator[PointRecord]:
        """Yield stored points a run at a time, or the selected source cells of one run."""
        stored_in = (
            MeasurementChannel.workspace_id == self.workspace_id,
            MeasurementChannel.run_id == Run.id,
        )
        runs = select(Run.id, Run.data_revision).where(Run.workspace_id == self.workspace_id)
        if selected is None:
            runs = runs.where(select(MeasurementChannel.id).where(*stored_in).exists())
            cells = None
        else:
            cells: dict[tuple[UUID, str], list[int]] = {}
            for row in selected:
                if (
                    row.source_id is not None
                    and row.column_name is not None
                    and row.row_index is not None
                ):
                    cells.setdefault((row.source_id, row.column_name), []).append(row.row_index)
            if not cells:
                return
            runs = runs.where(Run.id == run_id)
        for found_run, revision in self.db.execute(runs.order_by(Run.id)).all():
            acquisitions = select(MeasurementChannel.acquisition_id).where(
                MeasurementChannel.workspace_id == self.workspace_id,
                MeasurementChannel.run_id == found_run,
            )
            if cells is not None:
                acquisitions = acquisitions.where(
                    tuple_(MeasurementChannel.data_source_id, MeasurementChannel.column_name).in_(
                        sorted(cells)
                    )
                )
            acquisition_ids = self.db.scalars(
                acquisitions.distinct().order_by(MeasurementChannel.acquisition_id)
            ).all()
            for start in range(0, len(acquisition_ids), ACQUISITION_PAGE):
                channels = self.stored_channels(
                    found_run, acquisition_ids[start:start + ACQUISITION_PAGE]
                )
                if cells is not None:
                    channels = [
                        stored
                        for stored in channels
                        if (stored.channel.data_source_id, stored.channel.column_name) in cells
                    ]
                for lineage in self.channel_lineage(channels):
                    stored = lineage.stored
                    positions = (
                        range(stored.row_index.size)
                        if cells is None
                        else np.flatnonzero(
                            np.isin(
                                stored.row_index,
                                cells[(stored.channel.data_source_id, stored.channel.column_name)],
                            )
                        )
                    )
                    yield from self._points(lineage, revision, positions)

    def assay_query(self):
        """Include every assay in the selected workspace, including projection aliases."""
        return (
            select(
                AssayResult,
                Run.data_revision,
                DataSource,
                UploadedFile,
                Acquisition,
                assay_ineligibility_reason(
                    AssayResult, unit_fingerprints=self.unit_fingerprints
                ),
            )
            .join(Run, Run.id == AssayResult.run_id)
            .outerjoin(DataSource, DataSource.id == AssayResult.data_source_id)
            .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
            .outerjoin(Acquisition, Acquisition.id == AssayResult.acquisition_id)
            .where(Run.workspace_id == self.workspace_id)
        )

    def records(
        self,
        *,
        selected: list[ObservationReadiness] | None = None,
        run_id: UUID | None = None,
    ) -> Iterator[PointRecord | AssayRecord]:
        """Page both stores; selected apply batches never read another run's points."""
        yield from self.measurement_records(selected, run_id)
        query = self.assay_query()
        if selected is not None:
            ids = [row.observation_id for row in selected if row.kind != "measurement"]
            if not ids:
                return
            query = query.where(AssayResult.id.in_(ids))
        after = None
        while True:
            self.check_budget()
            page_query = query.order_by(AssayResult.id).limit(BATCH_SIZE)
            if after is not None:
                page_query = page_query.where(AssayResult.id > after)
            page = self.db.execute(page_query.execution_options(populate_existing=True)).all()
            if not page:
                break
            for assay, revision, source, uploaded, acquisition, reason in page:
                yield AssayRecord(
                    assay.run_id, revision, None, source, uploaded, acquisition, reason, assay
                )
            after = page[-1][0].id
            if len(page) < BATCH_SIZE:
                break

    def _evidence(self, record: PointRecord | AssayRecord) -> list:
        if isinstance(record, AssayRecord):
            return [_stored(record.assay)]
        lineage, position = record.lineage, record.position
        stored = lineage.stored
        review = int(lineage.review_of[position])
        return [
            {name: getattr(stored.channel, name) for name in _CHANNEL_EVIDENCE},
            {
                "row_index": int(stored.row_index[position]),
                "time_hours": float(stored.time_hours[position]),
                "instant": int(stored.instants[position]),
                "value": float(stored.value[position]),
                "stored_value": float(stored.stored_value[position]),
                "source_value": None
                if stored.source_value is None
                else float(stored.source_value[position]),
                "quality": CHANNEL_QUALITY_CODES[int(stored.quality[position])],
                "unavailable": bool(stored.unavailable[position]),
                "review": None if review < 0 else lineage.reviews[review],
            },
            _stored(record.mapping),
        ]

    def classify(self, record: PointRecord | AssayRecord) -> ObservationReadiness:
        """Separate proven meaning, replayable repair and explicit unresolved evidence."""
        self.check_budget()
        source_state = self.source_state(record.source, record.uploaded)
        approval = self.approvals.get(record.metric_id)
        canonical_unit_id = approval.canonical_unit_id if approval is not None else None
        projection = False
        if isinstance(record, PointRecord):
            channel = record.lineage.stored.channel
            kind = "measurement"
            source_unit_id = channel.source_unit_id
            observation_id = None
            ingestion_job_id, column_name = channel.ingestion_job_id, channel.column_name
            row_index = int(record.lineage.stored.row_index[record.position])
        else:
            assay = record.assay
            source_unit_id = assay.unit_id
            projection = assay.measurement_id is not None or (
                record.acquisition is not None
                and record.acquisition.source_kind == "timeseries"
                and (assay.observation_origin or {}).get("kind") == "source_cell"
            )
            kind = "assay_projection" if projection else "assay"
            observation_id = assay.id
            ingestion_job_id = column_name = row_index = None
        status, action, reason = "withheld", "contain", "unit_evidence_unreviewed"
        if projection:
            status, action, reason = "withheld", "preserve", "projection_alias"
        elif approval is None:
            status, action, reason = "withheld", "preserve", "outside_approved_pilot"
        elif record.acquisition is None:
            status, action, reason = "withheld", "contain", "acquisition_identity_missing"
        elif record.unit_reason is None and (
            source_unit_id in approval.source_unit_ids
            or (approval.absent_unit == "adopt_canonical" and source_unit_id is None)
        ):
            status, action, reason = "safe", "preserve", "pinned_unit_evidence"
        elif (
            isinstance(record, PointRecord)
            and record.unit_reason != MAPPING_UNCONFIRMED
            and self.historical_points(record.lineage, approval)[record.position]
        ):
            status, action, reason = "safe", "admit", "retained_source_unit_evidence"
        elif isinstance(record, AssayRecord) and self._historical_assay(record.assay, approval):
            status, action, reason = "safe", "admit", "retained_assay_unit_evidence"
        elif self._can_reprocess(record, approval) and source_state == "verified":
            status, action, reason = "repairable", "reprocess", "verified_source_reprocess_required"
        elif record.source is not None and source_state != "verified":
            status, action, reason = "unresolved", "contain", "retained_source_unavailable"
        else:
            reason = record.unit_reason or "source_unit_not_approved"
        return ObservationReadiness(
            kind=kind,
            observation_id=observation_id,
            ingestion_job_id=ingestion_job_id,
            source_id=record.source.id if record.source is not None else None,
            column_name=column_name,
            row_index=row_index,
            metric_id=record.metric_id,
            source_unit_id=source_unit_id,
            canonical_unit_id=canonical_unit_id,
            status=status,
            action=action,
            reason=reason,
            source_state=source_state,
            evidence_digest=readiness_digest(
                [
                    *self._evidence(record),
                    *[_stored(row) for row in (record.source, record.uploaded, record.acquisition)],
                    source_state,
                    self.catalogue_fingerprint,
                    self.plan_digest,
                ]
            ),
        )

    def historical_points(
        self, lineage: ChannelLineage, approval: PilotMetricApproval
    ) -> NDArray[np.bool_]:
        """Mark the points whose stored value the reported value and unit still explain.

        The unit symbol the source wrote is the one the channel's column mapping keeps.
        """
        stored, mapping = lineage.stored, lineage.mapping
        channel = stored.channel
        if self._historical is not None and self._historical[0] == channel.id:
            return self._historical[1]
        held = np.zeros(stored.row_index.size, dtype=np.bool_)
        source = self.units.get(channel.source_unit_id)
        values = reported_values(stored)
        if (
            channel.unit_id == approval.canonical_unit_id
            and channel.measurement_type_version
            == self.metrics[approval.metric_id].current_version
            and channel.unit_resolution == "resolved"
            and source is not None
            and source.id in approval.source_unit_ids
            and mapping is not None
            and self.resolver.resolve(mapping.unit_symbol_raw).unit is source
            and values is not None
        ):
            target = self.units[approval.canonical_unit_id]
            if source.id == target.id:
                held[:] = True
            else:
                expected = np.array(
                    [
                        normalize_value(value, source, target) if math.isfinite(value) else value
                        for value in values.tolist()
                    ],
                    dtype=np.float64,
                )
                held = (stored.stored_value == expected) | (
                    np.isnan(stored.stored_value) & np.isnan(expected)
                )
        self._historical = (channel.id, held)
        return held

    def _historical_assay(self, result: AssayResult, approval: PilotMetricApproval) -> bool:
        if (
            result.unit_id not in approval.source_unit_ids
            or result.measurement_type_version != self.metrics[approval.metric_id].current_version
        ):
            return False
        source, target = self.units[result.unit_id], self.units[approval.canonical_unit_id]
        if result.canonical_unit_id is None:
            return result.value_numeric is None and result.canonical_value_numeric is None
        if result.canonical_unit_id != target.id or result.value_numeric is None:
            return False
        if not math.isfinite(result.value_numeric):
            return False
        return _same_number(
            result.canonical_value_numeric, normalize_value(result.value_numeric, source, target)
        )

    def _can_reprocess(
        self, record: PointRecord | AssayRecord, approval: PilotMetricApproval
    ) -> bool:
        source, mapping = record.source, record.mapping
        if source is None:
            return False
        if source.source_kind == "assay":
            return record.unit_id in approval.source_unit_ids
        return (
            mapping is not None
            and mapping.is_confirmed
            and mapping.measurement_type_id == approval.metric_id
            and mapping.unit_resolution == "resolved"
            and mapping.unit_id in approval.source_unit_ids
        )

    def batches(self) -> Iterator[ReadinessBatch]:
        """Yield bounded run batches while reconciling every owner-scoped observation."""
        pending: dict[UUID, tuple[int, list[ObservationReadiness]]] = {}
        pending_count = 0
        for record in self.records():
            run_id = record.run_id
            if run_id not in pending:
                pending[run_id] = (record.run_revision, [])
            pending[run_id][1].append(self.classify(record))
            pending_count += 1
            if pending_count >= BATCH_SIZE:
                key = next(iter(pending))
                revision, observations = pending.pop(key)
                pending_count -= len(observations)
                yield self._batch(key, revision, observations)
        for run_id, (revision, observations) in pending.items():
            yield self._batch(run_id, revision, observations)

    def _batch(self, run_id, revision, observations):
        return ReadinessBatch(
            schema_version=2,
            workspace_id=self.workspace_id,
            run_id=run_id,
            expected_data_revision=str(revision),
            catalogue_fingerprint=self.catalogue_fingerprint,
            plan_digest=self.plan_digest,
            observations=observations,
        )


def readiness_counts(batches: Iterator[ReadinessBatch]) -> dict[str, int]:
    """Count canonical observations and projection aliases without pooling them."""
    counts: Counter = Counter()
    for batch in batches:
        for row in batch.observations:
            counts[f"{row.kind}.{row.status}"] += 1
            counts[f"{row.kind}.total"] += 1
    return dict(sorted(counts.items()))


def apply_readiness_batch(
    db: Session,
    batch: ReadinessBatch,
    plan: PilotCataloguePlan,
    *,
    expected_digest: str,
    ctx: AuditContext,
    reason: str,
    enqueue_repair: bool,
    deadline: float,
) -> dict:
    """Recheck one reviewed run batch, then contain/admit and optionally queue repair.

    The caller owns the bounded transaction and commits the review, revision, jobs and
    audit together. Source locks precede Run for compatibility with reprocessing;
    active source jobs are refused. A measurement's review is written to the channel row
    that stores its point. No value, quality or mapping is changed.
    """
    digest = readiness_digest(batch.model_dump(mode="json"))
    if digest != expected_digest:
        raise ValueError("Reviewed manifest digest does not match")
    if not ctx.actor_name.strip() or not reason.strip():
        raise ValueError("Operator identity and review reason are required")
    workspace = db.scalar(
        select(Workspace).where(Workspace.id == batch.workspace_id).with_for_update(read=True)
    )
    if workspace is None:
        raise ValueError("Workspace not found")
    source_ids = sorted({row.source_id for row in batch.observations if row.source_id is not None})
    if source_ids:
        locked_sources = db.scalars(
            select(DataSource.id)
            .where(
                DataSource.workspace_id == batch.workspace_id,
                DataSource.run_id == batch.run_id,
                DataSource.id.in_(source_ids),
            )
            .order_by(DataSource.id)
            .with_for_update()
        ).all()
        if locked_sources != source_ids:
            raise ValueError("Observation source scope changed")
        if (
            db.scalar(
                select(IngestionJob.id)
                .where(
                    IngestionJob.data_source_id.in_(source_ids),
                    INGESTION_ACTIVE.sql(IngestionJob.status),
                )
                .limit(1)
            )
            is not None
        ):
            raise ValueError("Drain active source ingestion before applying this batch")
    run = db.scalar(
        select(Run)
        .where(Run.id == batch.run_id, Run.workspace_id == batch.workspace_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if run is None:
        raise ValueError("Run not found")
    if str(run.data_revision) != batch.expected_data_revision:
        raise ValueError("Run revision changed; inventory and review a new batch")
    epoch = read_catalog_epoch(db)
    inventory = ReadinessInventory(db, batch.workspace_id, plan, deadline=deadline)
    if (
        inventory.plan_digest != batch.plan_digest
        or inventory.catalogue_fingerprint != batch.catalogue_fingerprint
    ):
        raise ValueError("Reviewed catalog changed")
    evaluated = [
        (record, inventory.classify(record))
        for record in inventory.records(selected=batch.observations, run_id=batch.run_id)
    ]
    current = {row.identity: row for _, row in evaluated}
    if (
        len(current) != len(batch.observations)
        or any(current.get(row.identity) != row for row in batch.observations)
        or any(record.run_id != batch.run_id for record, _ in evaluated)
    ):
        raise ValueError("Observation evidence changed; inventory and review a new batch")
    changed = 0
    reviewed: dict[UUID, tuple[StoredChannel, dict[int, dict]]] = {}
    repair_sources: set[UUID] = set()
    for record, row in evaluated:
        inventory.check_budget()
        if row.action == "preserve":
            continue
        decision = (
            "safe"
            if row.action == "admit"
            else "unresolved"
            if row.status == "unresolved"
            else "withheld"
        )
        review = {
            "schema_version": 1,
            "decision": decision,
            "metric_id": str(row.metric_id),
            "catalogue_fingerprint": inventory.unit_fingerprints[str(row.metric_id)],
            "manifest_digest": digest,
            "reason": reason.strip(),
            "actor": ctx.actor_name.strip(),
        }
        if isinstance(record, PointRecord):
            stored = record.lineage.stored
            review.update(
                {
                    "unit_id": _identity(stored.channel.unit_id),
                    "metric_version": stored.channel.measurement_type_version,
                }
            )
            row_index = int(stored.row_index[record.position])
            reviewed.setdefault(stored.channel.id, (stored, {}))[1][row_index] = review
        else:
            observation = record.assay
            review.update(
                {
                    "assay_result_id": str(observation.id),
                    "metric_version": observation.measurement_type_version,
                    "source_unit_id": str(observation.unit_id)
                    if observation.unit_id is not None
                    else None,
                    "canonical_unit_id": str(observation.canonical_unit_id)
                    if observation.canonical_unit_id is not None
                    else None,
                    "declared_canonical_unit_id": str(row.canonical_unit_id)
                    if row.canonical_unit_id is not None
                    else None,
                }
            )
            observation.result_metadata = {
                **(observation.result_metadata or {}),
                REVIEW_KEY: review,
            }
        changed += 1
        if enqueue_repair and row.action == "reprocess":
            repair_sources.add(row.source_id)
    queued = []
    if repair_sources:
        from app.workers.ingestion import enqueue_reprocess_job

        for source_id in sorted(repair_sources):
            inventory.check_budget()
            job = enqueue_reprocess_job(
                db,
                data_source_id=str(source_id),
                actor=ctx.actor_name.strip(),
                workspace_id=batch.workspace_id,
            )
            queued.append(str(job.id))
    if not changed:
        return {
            "manifest_digest": digest,
            "changed_observations": 0,
            "queued_job_ids": [],
            "repaired_observations": 0,
            "data_revision": str(run.data_revision),
        }
    db.flush()
    held = {
        row.id: row.unit_review
        for row in db.execute(
            select(MeasurementChannel.id, MeasurementChannel.unit_review)
            .where(MeasurementChannel.id.in_(sorted(reviewed)))
            .order_by(MeasurementChannel.id)
            .with_for_update()
        )
    }
    for channel_id, (stored, reviews) in sorted(reviewed.items()):
        db.execute(
            update(MeasurementChannel)
            .where(MeasurementChannel.id == channel_id)
            .values(
                unit_review=with_point_reviews(
                    held[channel_id], reviews, sorted(stored.row_index.tolist())
                )
            )
        )
    (revision,) = bump_run_data_revisions(
        db, workspace_id=batch.workspace_id, run_ids=[batch.run_id]
    )
    fence_catalog_epoch(db, epoch)
    report = {
        "manifest_digest": digest,
        "changed_observations": changed,
        "queued_job_ids": queued,
        "repaired_observations": 0,
        "data_revision": str(revision.data_revision),
    }
    if not log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(batch.run_id),
        workspace_id=batch.workspace_id,
        before={"data_revision": batch.expected_data_revision},
        after={"operation": "scientific_unit_readiness", "reason": reason.strip(), **report},
    ):
        raise RuntimeError("Scientific unit review audit was not staged")
    inventory.check_budget()
    return report
