"""Workspace historical-unit inventory and bounded, revalidated operator decisions."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.core.ingestion_status import INGESTION_ACTIVE
from app.core.digests import ASCII_COMPACT_FINITE, Sha256Stream, canonical_digest, sha256_hex
from app.models.domain import (
    Acquisition,
    AuditAction,
    AssayResult,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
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
from app.services.measurement_channels import follow_restamped_evidence, record_point_reviews
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    scientific_catalog_fingerprint,
    stale_normalized_condition,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import (
    EVIDENCE_KEY,
    MAPPING_UNCONFIRMED,
    REVIEW_KEY,
    assay_ineligibility_reason,
    measurement_ineligibility_reason,
)
from app.services.unit_conversion import conversion_rule_identity, normalize_value
from app.services.unit_resolution import UnitResolver
from app.services.upload_storage import resolve_upload_path

BATCH_SIZE = 1000
SOURCE_BYTE_LIMIT = 256 * 1024 * 1024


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


def _unit_never_reported(record: ReadinessRecord, normalized: MeasurementNormalized) -> bool:
    """Whether a curated row has no reported, effective or assumed unit."""
    raw, observation = record.raw, record.observation
    return (
        normalized.unit_resolution == "absent"
        and normalized.original_unit_id is None
        and normalized.unit_id is None
        and observation.unit_id is None
        and (normalized.norm_metadata or {}).get("unit_assumption") is None
        and raw is not None
        and not raw.unit_raw
    )


def _same_number(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return left == right or (math.isnan(left) and math.isnan(right))


@dataclass(frozen=True)
class ReadinessRecord:
    """One scoped observation with its retained lineage and current unit admission."""

    observation: Measurement | AssayResult
    run_revision: int | None
    normalized: MeasurementNormalized | None
    raw: MeasurementRaw | None
    mapping: MetricMapping | None
    source: DataSource | None
    uploaded: UploadedFile | None
    acquisition: Acquisition | None
    unit_reason: str | None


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
                "The pilot catalogue approval does not match a valid current catalogue"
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

    def measurement_query(self):
        """Include owner-scoped orphan curated rows through outer lineage joins."""
        return (
            select(
                Measurement,
                Run.data_revision,
                MeasurementNormalized,
                MeasurementRaw,
                MetricMapping,
                DataSource,
                UploadedFile,
                Acquisition,
                measurement_ineligibility_reason(
                    Measurement,
                    MeasurementNormalized,
                    unit_fingerprints=self.unit_fingerprints,
                ).label("unit_reason"),
            )
            .outerjoin(Run, Run.id == Measurement.run_id)
            .outerjoin(
                MeasurementNormalized,
                MeasurementNormalized.id == Measurement.normalized_measurement_id,
            )
            .outerjoin(
                MeasurementRaw, MeasurementRaw.id == MeasurementNormalized.raw_measurement_id
            )
            .outerjoin(MetricMapping, MetricMapping.id == MeasurementNormalized.metric_mapping_id)
            .outerjoin(DataSource, DataSource.id == MeasurementNormalized.data_source_id)
            .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
            .outerjoin(Acquisition, Acquisition.id == Measurement.acquisition_id)
            .where(Measurement.workspace_id == self.workspace_id)
        )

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
        self, *, selected: list[ObservationReadiness] | None = None
    ) -> Iterator[ReadinessRecord]:
        """Keyset-page both stores; selected apply batches never scan another run's rows."""
        for model, query in (
            (Measurement, self.measurement_query()),
            (AssayResult, self.assay_query()),
        ):
            if selected is not None:
                ids = [
                    row.observation_id
                    for row in selected
                    if (row.kind == "measurement") == (model is Measurement)
                ]
                if not ids:
                    continue
                query = query.where(model.id.in_(ids))
            after = None
            while True:
                self.check_budget()
                page_query = query.order_by(model.id).limit(BATCH_SIZE)
                if after is not None:
                    page_query = page_query.where(model.id > after)
                page = self.db.execute(page_query.execution_options(populate_existing=True)).all()
                if not page:
                    break
                for values in page:
                    if model is Measurement:
                        yield ReadinessRecord(*values)
                    else:
                        observation, revision, source, uploaded, acquisition, reason = values
                        yield ReadinessRecord(
                            observation,
                            revision,
                            None,
                            None,
                            None,
                            source,
                            uploaded,
                            acquisition,
                            reason,
                        )
                after = page[-1][0].id
                if len(page) < BATCH_SIZE:
                    break

    def classify(self, record: ReadinessRecord) -> ObservationReadiness:
        """Separate proven meaning, replayable repair and explicit unresolved evidence."""
        self.check_budget()
        observation = record.observation
        is_measurement = isinstance(observation, Measurement)
        source_state = self.source_state(record.source, record.uploaded)
        approval = self.approvals.get(observation.measurement_type_id)
        source_unit_id = (
            record.normalized.original_unit_id
            if record.normalized is not None
            else observation.unit_id
        )
        canonical_unit_id = approval.canonical_unit_id if approval is not None else None
        projection = not is_measurement and (
            observation.measurement_id is not None
            or (
                record.acquisition is not None
                and record.acquisition.source_kind == "timeseries"
                and (observation.observation_origin or {}).get("kind") == "source_cell"
            )
        )
        kind = "measurement" if is_measurement else "assay_projection" if projection else "assay"
        status, action, reason = "withheld", "contain", "unit_evidence_unreviewed"
        if projection:
            status, action, reason = "withheld", "preserve", "projection_alias"
        elif approval is None:
            status, action, reason = "withheld", "preserve", "outside_approved_pilot"
        elif observation.run_id is None or record.run_revision is None:
            status, action, reason = "unresolved", "preserve", "run_lineage_missing"
        elif record.acquisition is None:
            status, action, reason = "withheld", "contain", "acquisition_identity_missing"
        elif record.unit_reason is None and (
            source_unit_id in approval.source_unit_ids
            or (approval.absent_unit == "adopt_canonical" and source_unit_id is None)
        ):
            status, action, reason = "safe", "preserve", "pinned_unit_evidence"
        elif (
            is_measurement
            and record.unit_reason != MAPPING_UNCONFIRMED
            and self._historical_measurement(record, approval)
        ):
            status, action, reason = "safe", "admit", "retained_raw_unit_evidence"
        elif not is_measurement and self._historical_assay(record, approval):
            status, action, reason = "safe", "admit", "retained_assay_unit_evidence"
        elif self._can_reprocess(record, approval) and source_state == "verified":
            status, action, reason = "repairable", "reprocess", "verified_source_reprocess_required"
        elif record.source is not None and source_state != "verified":
            status, action, reason = "unresolved", "contain", "retained_source_unavailable"
        else:
            reason = record.unit_reason or "source_unit_not_approved"
        return ObservationReadiness(
            kind=kind,
            observation_id=observation.id,
            normalized_id=record.normalized.id if record.normalized is not None else None,
            source_id=record.source.id if record.source is not None else None,
            metric_id=observation.measurement_type_id,
            source_unit_id=source_unit_id,
            canonical_unit_id=canonical_unit_id,
            status=status,
            action=action,
            reason=reason,
            source_state=source_state,
            evidence_digest=readiness_digest(
                [
                    *[
                        _stored(row)
                        for row in (
                            observation,
                            record.normalized,
                            record.raw,
                            record.mapping,
                            record.source,
                            record.uploaded,
                            record.acquisition,
                        )
                    ],
                    source_state,
                    self.catalogue_fingerprint,
                    self.plan_digest,
                ]
            ),
        )

    def _historical_measurement(
        self, record: ReadinessRecord, approval: PilotMetricApproval
    ) -> bool:
        normalized, raw = record.normalized, record.raw
        observation = record.observation
        if normalized is None or raw is None:
            return False
        if (
            observation.measurement_type_id != normalized.measurement_type_id
            or observation.measurement_type_version != normalized.measurement_type_version
            or observation.unit_id != normalized.unit_id
            or normalized.unit_id != approval.canonical_unit_id
            or normalized.measurement_type_version
            != self.metrics[approval.metric_id].current_version
            or not _same_number(normalized.original_value, raw.value_numeric)
            or (normalized.norm_metadata or {}).get("unit_assumption") is not None
        ):
            return False
        reported = self.resolver.resolve(raw.unit_raw).unit
        if (
            reported is None
            or reported.id not in approval.source_unit_ids
            or normalized.original_unit_id != reported.id
            or normalized.unit_resolution != "resolved"
        ):
            return False
        target = self.units[approval.canonical_unit_id]
        if reported.id != target.id and (normalized.norm_metadata or {}).get(
            "conversion_rule"
        ) != conversion_rule_identity(reported, target):
            return False
        expected = (
            normalize_value(raw.value_numeric, reported, target)
            if raw.value_numeric is not None and math.isfinite(raw.value_numeric)
            else raw.value_numeric
        )
        return _same_number(normalized.value_numeric, expected)

    def _historical_assay(self, record: ReadinessRecord, approval: PilotMetricApproval) -> bool:
        result = record.observation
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

    def _can_reprocess(self, record: ReadinessRecord, approval: PilotMetricApproval) -> bool:
        source, mapping = record.source, record.mapping
        if source is None:
            return False
        if source.source_kind == "assay":
            return record.observation.unit_id in approval.source_unit_ids
        return (
            mapping is not None
            and mapping.is_confirmed
            and mapping.measurement_type_id == approval.metric_id
            and mapping.unit_resolution == "resolved"
            and mapping.unit_id in approval.source_unit_ids
        )

    def superseded_evidence_reason(self, record: ReadinessRecord) -> str | None:
        """Return why superseded normalized evidence cannot be restamped, or None if it holds.

        The recorded mapping decision must still describe the row and the current
        catalogue, and the retained raw value must re-resolve and re-convert to the
        stored value under the approved current units. A row whose source never reported
        a unit is withheld under every canonical target, so a changed target does not
        change its admission.
        """
        normalized = record.normalized
        assert normalized is not None, "only a row with normalized evidence is restamped"
        approval = self.approvals.get(normalized.measurement_type_id)
        if approval is None:
            return "outside_approved_pilot"
        metric = self.metrics[normalized.measurement_type_id]
        evidence = (normalized.norm_metadata or {}).get(EVIDENCE_KEY) or {}
        unreported = _unit_never_reported(record, normalized)
        expected = {
            "schema_version": 1,
            "metric_id": str(normalized.measurement_type_id),
            "metric_version": normalized.measurement_type_version,
            "source_unit_id": _identity(normalized.original_unit_id),
            "effective_unit_id": _identity(normalized.unit_id),
            "unit_resolution": normalized.unit_resolution,
        }
        if not unreported:
            expected["canonical_unit_id"] = _identity(metric.default_unit_id)
        if any(evidence.get(key) != value for key, value in expected.items()):
            return "unit_evidence_changed"
        if unreported:
            return None
        if not self._historical_measurement(record, approval):
            return "unit_evidence_changed"
        return None

    def batches(self) -> Iterator[ReadinessBatch]:
        """Yield bounded run batches while reconciling every owner-scoped observation."""
        pending: dict[UUID | None, tuple[int | None, list[ObservationReadiness]]] = {}
        pending_count = 0
        for record in self.records():
            run_id = record.observation.run_id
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
            schema_version=1,
            workspace_id=self.workspace_id,
            run_id=run_id,
            expected_data_revision=str(revision) if revision is not None else None,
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
    active source jobs are refused. No curated value, quality or mapping is changed.
    """
    digest = readiness_digest(batch.model_dump(mode="json"))
    if digest != expected_digest:
        raise ValueError("Reviewed manifest digest does not match")
    if not ctx.actor_name.strip() or not reason.strip():
        raise ValueError("Operator identity and review reason are required")
    if batch.run_id is None:
        raise ValueError("An orphan observation has no run revision for a scoped apply")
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
        raise ValueError("Reviewed catalogue changed")
    evaluated = [
        (record, inventory.classify(record))
        for record in inventory.records(selected=batch.observations)
    ]
    current = {(row.kind, row.observation_id): row for _, row in evaluated}
    if (
        len(current) != len(batch.observations)
        or any(current.get((row.kind, row.observation_id)) != row for row in batch.observations)
        or any(record.observation.run_id != batch.run_id for record, _ in evaluated)
    ):
        raise ValueError("Observation evidence changed; inventory and review a new batch")
    changed = 0
    reviewed_points: list[Measurement] = []
    repair_sources: set[UUID] = set()
    for record, row in evaluated:
        inventory.check_budget()
        if row.action == "preserve":
            continue
        observation = record.observation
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
        if isinstance(observation, Measurement):
            review.update(
                {
                    "normalized_id": str(row.normalized_id)
                    if row.normalized_id is not None
                    else None,
                    "unit_id": str(observation.unit_id)
                    if observation.unit_id is not None
                    else None,
                    "metric_version": observation.measurement_type_version,
                }
            )
            observation.measurement_metadata = {
                **(observation.measurement_metadata or {}),
                REVIEW_KEY: review,
            }
            reviewed_points.append(observation)
        else:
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
    record_point_reviews(db, reviewed_points)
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


def restamp_superseded_evidence(
    db: Session,
    workspace_id: UUID,
    plan: PilotCataloguePlan,
    *,
    after: tuple[UUID, UUID] | None,
    ctx: AuditContext | None,
    reason: str | None,
    deadline: float,
) -> dict:
    """Re-evaluate one page of stale normalized evidence and stamp rows whose evidence holds.

    Rows recorded under a superseded fingerprint (an older global catalogue digest or an
    earlier per-metric digest) get their metric's current fingerprint when the recorded
    unit decision still matches the row, the current catalogue and the retained raw
    value. Other rows keep their fingerprint and stay stale. A page holds one run's rows,
    keyed by ``(run_id, measurement_id)``, so it needs one revision and one audit. Rows
    without a run or a curated measurement are left to ``stale_rows_outside_runs``.
    Without ``ctx`` the page is
    read-only. With it, the caller commits the restamp, the run revisions and their audit
    together. Values, quality, reviews and mappings are not changed.
    """
    if ctx is not None and (not ctx.actor_name.strip() or not (reason or "").strip()):
        raise ValueError("Operator identity and restamp reason are required")
    stale = stale_normalized_condition(unit_evidence_fingerprints(db))
    page = (
        select(Measurement.id, Measurement.run_id, MeasurementNormalized.data_source_id)
        .join(
            MeasurementNormalized,
            MeasurementNormalized.id == Measurement.normalized_measurement_id,
        )
        .where(Measurement.workspace_id == workspace_id, Measurement.run_id.is_not(None), stale)
        .order_by(Measurement.run_id, Measurement.id)
        .limit(BATCH_SIZE)
    )
    if after is not None:
        page = page.where(tuple_(Measurement.run_id, Measurement.id) > tuple_(*after))
    candidates = db.execute(page).all()
    if not candidates:
        return {
            "applied": ctx is not None, "examined": 0, "restamped": 0, "reasons": {},
            "last_key": None,
        }
    candidates = [row for row in candidates if row.run_id == candidates[0].run_id]
    if ctx is not None:
        if db.scalar(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(read=True)
        ) is None:
            raise ValueError("Workspace not found")
        source_ids = sorted({row.data_source_id for row in candidates})
        db.scalars(
            select(DataSource.id).where(DataSource.id.in_(source_ids))
            .order_by(DataSource.id).with_for_update()
        ).all()
        if db.scalar(
            select(IngestionJob.id).where(
                IngestionJob.data_source_id.in_(source_ids),
                INGESTION_ACTIVE.sql(IngestionJob.status),
            ).limit(1)
        ) is not None:
            raise ValueError("Drain active source ingestion before restamping evidence")
        db.scalars(
            select(Run.id).where(Run.id == candidates[0].run_id).with_for_update()
        ).all()
    epoch = read_catalog_epoch(db)
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=deadline)
    current = set(inventory.unit_fingerprints.values())
    rows = db.execute(
        inventory.measurement_query()
        .where(Measurement.id.in_([row.id for row in candidates]))
        .order_by(Measurement.id)
        .execution_options(populate_existing=True)
    ).all()
    reasons: Counter = Counter()
    restamped: Counter = Counter()
    channels: set[tuple[UUID, UUID]] = set()
    for values in rows:
        inventory.check_budget()
        record = ReadinessRecord(*values)
        normalized = record.normalized
        assert normalized is not None, "the page joins each candidate to its normalized row"
        evidence = (normalized.norm_metadata or {}).get(EVIDENCE_KEY) or {}
        if evidence.get("catalogue_fingerprint") in current:
            continue
        failure = inventory.superseded_evidence_reason(record)
        if failure is not None:
            reasons[failure] += 1
            continue
        restamped[record.observation.run_id] += 1
        if normalized.acquisition_source_segment_id is not None:
            channels.add((normalized.job_id, normalized.acquisition_source_segment_id))
        if ctx is not None:
            normalized.norm_metadata = {
                **(normalized.norm_metadata or {}),
                EVIDENCE_KEY: {
                    **evidence,
                    "catalogue_fingerprint": inventory.unit_fingerprints[
                        str(normalized.measurement_type_id)
                    ],
                },
            }
    report = {
        "applied": ctx is not None,
        "examined": len(rows),
        "restamped": sum(restamped.values()),
        "reasons": dict(sorted(reasons.items())),
        "last_key": [str(candidates[-1].run_id), str(candidates[-1].id)],
    }
    if ctx is None or not restamped:
        return report
    db.flush()
    follow_restamped_evidence(db, channels)
    changed_runs = [run_id for run_id in restamped if run_id is not None]
    before = dict(db.execute(
        select(Run.id, Run.data_revision).where(Run.id.in_(changed_runs))
    ).all())
    revisions = bump_run_data_revisions(db, workspace_id=workspace_id, run_ids=changed_runs)
    fence_catalog_epoch(db, epoch)
    for revision in revisions:
        if not log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.RUN,
            target_id=str(revision.run_id),
            workspace_id=workspace_id,
            before={"data_revision": str(before[revision.run_id])},
            after={
                "operation": "scientific_unit_evidence_restamp",
                "reason": (reason or "").strip(),
                "restamped_observations": restamped[revision.run_id],
                "data_revision": str(revision.data_revision),
            },
        ):
            raise RuntimeError("Scientific unit evidence restamp audit was not staged")
    inventory.check_budget()
    return report


def stale_rows_outside_runs(db: Session, workspace_id: UUID) -> dict[str, int]:
    """Count a workspace's stale normalized rows that the run-scoped restamp cannot reach."""
    stale = stale_normalized_condition(unit_evidence_fingerprints(db))
    curated = select(Measurement.id).where(
        Measurement.normalized_measurement_id == MeasurementNormalized.id
    ).exists()
    uncurated = db.scalar(
        select(func.count()).select_from(MeasurementNormalized)
        .join(DataSource, DataSource.id == MeasurementNormalized.data_source_id)
        .where(DataSource.workspace_id == workspace_id, stale, ~curated)
    )
    orphaned = db.scalar(
        select(func.count()).select_from(Measurement)
        .join(
            MeasurementNormalized,
            MeasurementNormalized.id == Measurement.normalized_measurement_id,
        )
        .where(Measurement.workspace_id == workspace_id, Measurement.run_id.is_(None), stale)
    )
    return {
        key: value
        for key, value in (("run_lineage_missing", orphaned), ("uncurated", uncurated))
        if value
    }
