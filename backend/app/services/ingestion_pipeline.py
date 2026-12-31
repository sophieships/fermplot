import logging
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, undefer

from app.core.ambr.producer import Ambr250Producer
from app.core.assay_rows import AssayCSVError, ParsedAssayRow
from app.core.clock import database_now
from app.core.csv_processor import CSVProcessor
from app.core.digests import sha256_hex
from app.core.duplicate_timestamps import (
    DUPLICATE_TIME_DETAIL_LIMIT,
    DuplicateMetricInstantError,
    duplicate_relative_time_groups,
)
from app.core.ingestion_status import (
    INGESTION_JOB,
    INGESTION_SUPERSEDABLE,
    IngestionActor,
    IngestionJobStatus,
)
from app.core.layout_profile import LayoutRefusal, RecordingClock, fingerprint_layout
from app.core.parse_refusal_codes import DUPLICATE_TIMESTAMP_CODE, NON_FINITE_VALUE
from app.core.performance import performance_timing_enabled, process_memory_bytes
from app.core.profiled_table import ProfiledTableProducer
from app.core.quality import ValidationFlag, build_validation_flag
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.core.record_producer_registry import (
    is_current,
    record_producer,
    record_producer_type,
)
from app.core.record_producers import unsupported_interpretation_result
from app.core.release import running_release
from app.core.source_file import SOURCE_CHECKSUM_MISMATCH, SourceFileError
from app.core.source_interpretation import (
    SourceInterpretation,
    current_interpretation,
    stored_interpretation,
)
from app.core.state_machine import transition
from app.core.strict_timestamp import ParsedTimestamp
from app.kernel.refusals import CodedError
from app.models.domain import (
    AssayResult,
    AuditAction,
    CurationAction,
    DataSource,
    DataSourceKind,
    DataSourceOriginProvenance,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    RunOriginKind,
    Sample,
    SampleImport,
    TargetType,
    Unit,
    UnitResolutionState,
    UploadedFile,
)
from app.services.acquisitions import (
    ASSAY_CHANNEL,
    ChannelTokenCollision,
    ensure_source_segment,
)
from app.services.assay_csv import (
    parse_assay_csv,
    summarize_assay_csv,
)
from app.services.assay_failure_messages import corrected_assay_conflict_message
from app.services.assay_replay import (
    corrected_assays,
    matches_corrected_value,
    replace_assay_generation,
)
from app.services.assay_sample_metadata import ResolvedSampleMetadata, resolve_sample_metadata
from app.services.assay_samples import (
    AssaySampleRefused,
    create_imported_sample,
    reconcile_assay_sample,
    reported_sample_fields,
    sample_metadata_snapshot,
)
from app.services.attempt_lease import AttemptProgress
from app.services.audit import log_event, stage_required_audit
from app.services.audit_context import AuditContext, is_audit_strict
from app.services.audit_snapshots import JobSnapshot, job_snapshot
from app.services.channel_rules import (
    RULES_STALE,
    Rules,
    bind_channel,
    pinned_rules,
    previous_answers,
    profile_unit,
    stale_rules,
)
from app.services.column_resolution import (
    ColumnResolution,
    mapped_metrics,
    recheck_retained_gas_flows,
    resolution_status,
    reusable_layout_mappings,
    review_collisions,
)
from app.services.curation_replay import load_replay_actions, replay_curation_actions
from app.services.empty_ingestion import (
    EMPTY_PARSE_CODE,
    empty_ingestion_code,
    unnormalized_failure,
    unparsed_failure,
)
from app.services.gas_flow_check import GasFlowStamp
from app.services.ingestion_artifacts import (
    demote_empty_ingestion_artifacts,
    restore_demoted_ingestion_artifacts,
)
from app.services.measurement_channels import ChannelPoint, write_generation_channels
from app.services.metric_resolver import MetricResolver
from app.services.quality_rules import RuleEngine, RulePoints
from app.services.run_origin_sample_hours import RunOriginHoursDisagree
from app.services.run_time_frame_publication import RunOriginChanged, publish_ingestion_time_frame
from app.services.sample_writes import (
    apply_assay_quality_rules,
    create_assay_result,
    lock_assay_metrics,
)
from app.services.scientific_catalog import (
    CatalogueEpochChanged,
    read_catalog_epoch,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import (
    EVIDENCE_KEY,
    record_normalization_unit_evidence,
    retained_profile_revisions,
    reviewed_column_units,
)
from app.services.superseded_snapshots import capture_superseded_generation_snapshots
from app.services.unit_conversion import (
    ColumnConversion,
    ConversionOverflowError,
    NonFiniteValueError,
)
from app.services.unit_resolution import (
    UNIT_INCOMPATIBLE_CODE,
    UNIT_NOTICE_REASONS,
    UNIT_VALUE_NOT_FINITE_CODE,
    AssayUnitIncompatibleError,
    UnitResolver,
    load_unit_resolver,
    refuse_incompatible_assay_units,
)
from app.services.upload_storage import resolve_upload_path

logger = logging.getLogger(__name__)

KEPT_MAPPING = or_(
    MetricMapping.is_confirmed.is_(True),
    MetricMapping.resolution_method == "manual",
    MetricMapping.unit_origin.is_not_distinct_from("mapping"),
)


@dataclass(slots=True)
class ParsedPoint:
    """One parsed source cell passed from parse to normalize in memory."""

    job_id: UUID
    data_source_id: UUID
    acquisition_id: UUID
    acquisition_source_segment_id: UUID
    row_index: int
    column_name: str
    time_raw: str | None
    time_hours: float
    ts_utc: datetime | None
    value_raw: str | None
    value_numeric: float | None
    value_condition: str
    unit_raw: str | None
    raw_metadata: dict[str, Any] | None


@dataclass(slots=True)
class NormalizedPoint:
    """One normalized observation passed through validate and curate in memory."""

    job_id: UUID
    data_source_id: UUID
    acquisition_id: UUID
    acquisition_source_segment_id: UUID
    row_index: int
    column_name: str
    measurement_type_id: UUID | None
    measurement_type_version: int | None
    metric_mapping_id: UUID | None
    time_hours: float
    ts_utc: datetime | None
    time_source: str
    timezone: str | None
    unit_id: UUID | None
    unit_resolution: str
    original_unit_id: UUID | None
    value_numeric: float | None
    original_value: float | None
    value_condition: str
    quality: str
    norm_metadata: dict[str, Any] | None = None
    validation_flags: list[ValidationFlag] | None = None


def _naming_source(
    code: str | None, context: dict[str, Any] | None, data_source_id: str
) -> dict[str, Any] | None:
    if code != SOURCE_CHECKSUM_MISMATCH:
        return context
    return {"data_source_id": str(data_source_id), **(context or {})}


class CodedIngestionInputError(CodedError, ValueError):
    """Carry a stable parser code across the worker's rollback boundary."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, context=context)


class AssayRowResolutionError(CodedIngestionInputError):
    """Report a row-level assay registry or dimension failure with its stable code."""


class IngestionPipeline:
    def __init__(self, db: Session, *, progress: AttemptProgress | None = None) -> None:
        self._db = db
        self._progress = progress
        self._parsed_catalogue_epoch: int | None = None
        self._column_labels: dict[str, str] = {}

    def _publish_progress(self, job: IngestionJob) -> None:
        """Commit attempt step state outside the scientific transaction.

        Lease-fenced attempts never write the job row inside the scientific
        transaction; the worker owns that row (#639).
        """
        if self._progress is not None:
            self._progress.record(job)

    def _enter_step(self, job: IngestionJob, step: str) -> None:
        job.current_step = step
        self._publish_progress(job)

    def _job_audit_snapshot(self, job: IngestionJob) -> JobSnapshot:
        return job_snapshot(job)

    def _job_workspace_id(self, job: IngestionJob) -> UUID | None:
        step_details = job.step_details or {}
        value = step_details.get("workspace_id")
        worker_details = step_details.get("worker")
        if value is None and isinstance(worker_details, dict):
            value = worker_details.get("workspace_id")
        return UUID(str(value)) if value is not None else None

    def run(
        self,
        file_path: str,
        data_source_id: str,
        run_id: str,
        timezone: str | None,
        actor: str,
        ctx: AuditContext | None = None,
        job: IngestionJob | None = None,
        workspace_id: str | UUID | None = None,
    ) -> IngestionJob:
        data_source = self._db.get(DataSource, data_source_id)
        if data_source is None:
            raise ValueError(f"DataSource {data_source_id} not found")
        resolved_workspace_id = self._validate_workspace_inputs(
            data_source,
            run_id,
            workspace_id,
        )
        interpretation = stored_interpretation(data_source)
        ctx = ctx or AuditContext(actor_name=actor, source="system")
        # Pending DataSource INSERTs must be flushed before child writes reference them.
        self._db.flush()

        short_circuit = self._short_circuit_completed_job(
            job, data_source, data_source_id, ctx, actor
        )
        if short_circuit is not None:
            return short_circuit

        job, running_snapshot = self._transition_to_running(
            job,
            data_source_id,
            actor,
            ctx,
            resolved_workspace_id,
        )

        try:
            self._step_intake(job, file_path, data_source)
            self._reset_generation(job)
            parsed_origin, parsed_points = self._step_parse(
                job, file_path, data_source_id, interpretation
            )
            norm_points = self._step_normalize(
                job, data_source_id, timezone, interpretation, parsed_points
            )
            self._step_validate(job, norm_points)
            self._step_curate(
                job,
                run_id,
                timezone,
                data_source_id,
                resolved_workspace_id,
                norm_points,
            )
            if self._empty_ingestion_failure(job) is None:
                self._publish_run_time_axis(job, data_source, parsed_origin)
            self._complete_job(job, ctx, running_snapshot)
        except Exception as exc:
            self._handle_pipeline_failure(job, ctx, running_snapshot, exc)
            raise

        return job

    def run_assay(
        self,
        file_path: str,
        data_source_id: str,
        run_id: str,
        timezone: str | None,
        actor: str,
        ctx: AuditContext | None = None,
        job: IngestionJob | None = None,
        workspace_id: str | UUID | None = None,
        replace: bool = False,
    ) -> IngestionJob:
        data_source = self._db.get(DataSource, data_source_id)
        if data_source is None:
            raise ValueError(f"DataSource {data_source_id} not found")
        resolved_workspace_id = self._validate_workspace_inputs(
            data_source,
            run_id,
            workspace_id,
        )
        interpretation = stored_interpretation(data_source)
        ctx = ctx or AuditContext(actor_name=actor, source="system")
        self._db.flush()

        short_circuit = (
            None
            if replace
            else self._short_circuit_completed_job(job, data_source, data_source_id, ctx, actor)
        )
        if short_circuit is not None:
            return short_circuit

        job, running_snapshot = self._transition_to_running(
            job,
            data_source_id,
            actor,
            ctx,
            resolved_workspace_id,
        )

        try:
            self._step_intake(job, file_path, data_source)
            self._reset_generation(job)
            self._step_assay_ingest(
                job,
                file_path,
                run_id,
                timezone,
                data_source_id,
                ctx,
                resolved_workspace_id,
                interpretation=interpretation,
                expected_checksum=data_source.checksum,
            )
            if replace:
                self._replace_canonical_generation(job, data_source, ctx)
            self._complete_job(job, ctx, running_snapshot)
        except Exception as exc:
            self._handle_pipeline_failure(job, ctx, running_snapshot, exc)
            raise

        return job

    def _short_circuit_completed_job(
        self,
        job: IngestionJob | None,
        data_source: DataSource,
        data_source_id: str,
        ctx: AuditContext,
        actor: str,
    ) -> IngestionJob | None:
        existing_job = self._find_completed_job(data_source)
        if existing_job is None:
            return None
        if job is not None:
            before_snapshot = self._job_audit_snapshot(job)
            job.status = IngestionJobStatus.SUPERSEDED
            job.current_step = "deduplicated"
            job.actor = actor
            job.error_message = None
            job.error_detail = None
            job.completed_at = database_now(self._db)
            self._db.flush()
            log_event(
                self._db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.INGESTION_JOB,
                target_id=str(job.id),
                before=before_snapshot,
                after=self._job_audit_snapshot(job),
                workspace_id=data_source.workspace_id,
                idempotency_key=self._worker_event_key(job, "superseded"),
            )
            return job
        logger.info(
            "Returning existing completed job %s for data_source %s",
            existing_job.id,
            data_source_id,
        )
        return existing_job

    def _transition_to_running(
        self,
        job: IngestionJob | None,
        data_source_id: str,
        actor: str,
        ctx: AuditContext,
        workspace_id: UUID | None = None,
    ) -> tuple[IngestionJob, JobSnapshot]:
        before_snapshot = None
        if job is None:
            job = IngestionJob(
                data_source_id=data_source_id,
                status="running",
                step_details=(
                    {"workspace_id": str(workspace_id)} if workspace_id is not None else {}
                ),
                started_at=database_now(self._db),
                actor=actor,
                release=running_release(),
            )
            self._db.add(job)
        else:
            before_snapshot = self._job_audit_snapshot(job)
            job.status = "running"
            job.started_at = job.started_at or database_now(self._db)
            job.completed_at = None
            job.actor = actor
            job.error_message = None
            job.error_detail = None
            if job.step_details is None:
                job.step_details = {}
        self._db.flush()
        running_snapshot = self._job_audit_snapshot(job)
        log_event(
            self._db,
            ctx=ctx,
            action=AuditAction.UPDATE if before_snapshot is not None else AuditAction.CREATE,
            target_type=TargetType.INGESTION_JOB,
            target_id=str(job.id),
            before=before_snapshot,
            after=running_snapshot,
            workspace_id=workspace_id,
            idempotency_key=self._worker_event_key(job, "started"),
        )
        return job, running_snapshot

    def _validate_workspace_inputs(
        self,
        data_source: DataSource,
        run_id: str | UUID,
        workspace_id: str | UUID | None,
    ) -> UUID:
        if workspace_id is None:
            raise ValueError("Workspace snapshot is required for ingestion")
        resolved_workspace_id = UUID(str(workspace_id))
        if data_source.workspace_id != resolved_workspace_id:
            raise ValueError("Data source workspace does not match ingestion snapshot")
        run = self._db.get(Run, run_id)
        if run is None or run.workspace_id != resolved_workspace_id or data_source.run_id != run.id:
            raise ValueError("Run workspace does not match ingestion snapshot")
        if data_source.uploaded_file_id is not None:
            uploaded_file = self._db.get(
                UploadedFile,
                data_source.uploaded_file_id,
            )
            if uploaded_file is None or uploaded_file.workspace_id != resolved_workspace_id:
                raise ValueError("Uploaded file workspace does not match ingestion snapshot")
        return resolved_workspace_id

    def _complete_job(
        self,
        job: IngestionJob,
        ctx: AuditContext,
        running_snapshot: JobSnapshot,
    ) -> None:
        """Finalize a job as completed, or failed when it produced no data."""
        failure = self._empty_ingestion_failure(job)
        # Set completed_at before status: chk_ingestion_jobs_terminal_completed_at rejects
        # a terminal row without it, and intermediate queries may autoflush.
        job.completed_at = database_now(self._db)
        if failure is None:
            job.status = "completed"
            job.error_message = None
            job.error_detail = None
            restore_demoted_ingestion_artifacts(self._db, job, ctx)
        else:
            message, detail = failure
            job.status = "failed"
            job.error_message = message
            job.error_detail = detail
            demote_empty_ingestion_artifacts(self._db, job, message, ctx, error_code=detail["code"])
        self._db.flush()
        log_event(
            self._db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.INGESTION_JOB,
            target_id=str(job.id),
            before=running_snapshot,
            after=self._job_audit_snapshot(job),
            workspace_id=self._job_workspace_id(job),
            idempotency_key=self._worker_event_key(job, "completed"),
        )

    def _empty_ingestion_failure(
        self,
        job: IngestionJob,
    ) -> tuple[str, dict[str, Any]] | None:
        details = job.step_details or {}
        parse = details.get("parse")
        normalize = details.get("normalize")
        if not isinstance(parse, dict) or not isinstance(normalize, dict):
            return None
        rows_parsed = int(parse.get("rows_parsed") or 0)
        code = empty_ingestion_code(rows_parsed, int(normalize.get("rows_normalized") or 0))
        if code == EMPTY_PARSE_CODE:
            return self._unparsed_ingestion_failure(job)
        if (
            code is None
            or normalize.get("resolution_status", {}).get("ambiguous")
            or normalize.get("dismissed_columns")
        ):
            return None

        catalog_size = self._db.query(MeasurementType).count()
        unresolved_columns = normalize.get("unresolved_columns")
        if not isinstance(unresolved_columns, list):
            unresolved_columns = []
        source = self._db.get(DataSource, job.data_source_id)
        if source is None:
            raise ValueError(f"Ingestion job {job.id} is missing data source {job.data_source_id}")
        producer_type = record_producer_type(stored_interpretation(source))
        return unnormalized_failure(
            rows_parsed,
            catalog_size,
            unresolved_columns,
            self._column_labels,
            source_format=producer_type.source_format,
            column_noun=producer_type.column_noun,
        )

    def _handle_pipeline_failure(
        self,
        job: IngestionJob,
        ctx: AuditContext,
        running_snapshot: JobSnapshot,
        error: Exception,
    ) -> None:
        """Mark the job failed, skipping DB writes if a SQLAlchemyError aborted the transaction.

        Further SQL on an aborted transaction raises ``InFailedSqlTransaction`` and masks
        the original error; the caller rolls back and records the failure.
        """
        aborted = isinstance(error, SQLAlchemyError)
        if not aborted:
            job.completed_at = database_now(self._db)
        job.status = "failed"
        job.error_message = str(error)
        if aborted:
            return
        self._db.flush()

        try:
            log_event(
                self._db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.INGESTION_JOB,
                target_id=str(job.id),
                before=running_snapshot,
                after=self._job_audit_snapshot(job),
                workspace_id=self._job_workspace_id(job),
                idempotency_key=self._worker_event_key(job, "failed"),
            )
        except Exception:
            logger.error(
                "Audit event for ingestion failure was lost for job %s (strict=%s)",
                job.id,
                is_audit_strict(),
                exc_info=True,
            )
            if is_audit_strict():
                raise

    @staticmethod
    def _worker_event_key(job: IngestionJob, event: str) -> str:
        prefix = f"{job.id}:{job.job_attempt or 0}:"
        key = f"{prefix}{event}"
        if len(key) <= 160:
            return key
        return f"{prefix}{sha256_hex(event.encode('utf-8'))}"

    def _reset_generation(self, job: IngestionJob) -> None:
        """Remove artifacts owned by this incomplete generation; keep this attempt's intake."""
        self._db.query(AssayResult).filter(AssayResult.ingestion_job_id == job.id).delete(
            synchronize_session=False
        )
        self._db.query(SampleImport).filter(SampleImport.ingestion_job_id == job.id).delete(
            synchronize_session=False
        )
        self._db.query(MeasurementChannel).filter(
            MeasurementChannel.ingestion_job_id == job.id
        ).delete(synchronize_session=False)
        details = job.step_details if isinstance(job.step_details, dict) else {}
        job.step_details = {
            key: value
            for key, value in details.items()
            if key in {"worker", "workspace_id", "intake"}
        }
        self._db.flush()

    def _resolve_target_unit(
        self,
        measurement_type: MeasurementType,
        source_unit: Unit | None,
        resolver: UnitResolver,
    ) -> tuple[Unit | None, dict[str, Any] | None]:
        """Return the metric's canonical unit, else the source unit, and any error metadata."""
        try:
            canonical = resolver.canonical_unit(measurement_type)
        except ValueError as exc:
            logger.error("%s", exc)
            return source_unit, {"unit_normalized": False, "unit_normalization_error": str(exc)}
        return (source_unit if canonical is None else canonical), None

    def _unresolved_normalized_point(
        self,
        raw: ParsedPoint,
        mapping: MetricMapping,
        measurement_type: MeasurementType | None,
    ) -> NormalizedPoint:
        """Preserve the source reading when the metric or its unit did not resolve.

        An unknown symbol cannot use the metric default, even for display.
        """
        supplied = mapping.unit_symbol_raw or raw.unit_raw
        return NormalizedPoint(
            job_id=raw.job_id,
            data_source_id=raw.data_source_id,
            acquisition_id=raw.acquisition_id,
            acquisition_source_segment_id=raw.acquisition_source_segment_id,
            row_index=raw.row_index,
            column_name=raw.column_name,
            measurement_type_id=measurement_type.id if measurement_type is not None else None,
            measurement_type_version=measurement_type.current_version
            if measurement_type is not None
            else None,
            metric_mapping_id=mapping.id,
            time_hours=raw.time_hours,
            ts_utc=raw.ts_utc,
            time_source=(raw.raw_metadata or {}).get("time_source", "export"),
            timezone=(raw.raw_metadata or {}).get("timestamp_timezone")
            if raw.ts_utc is not None
            else None,
            unit_id=None,
            unit_resolution=UnitResolutionState.EXPLICIT_UNRESOLVED.value
            if measurement_type is not None
            else mapping.unit_resolution,
            original_unit_id=None,
            value_numeric=raw.value_numeric,
            original_value=raw.value_numeric,
            value_condition=raw.value_condition,
            quality="suspect",
            norm_metadata={
                "unit_normalized": False,
                "unit_normalization_error": f"unresolved unit symbol {supplied!r}"
                if measurement_type is not None
                else "unassigned metric",
                "source_unit_symbol": supplied,
            },
        )

    def _incompatible_normalized_point(
        self,
        raw: ParsedPoint,
        mapping: MetricMapping,
        measurement_type: MeasurementType,
        source_unit: Unit,
        target_unit: Unit,
    ) -> NormalizedPoint:
        """Build a suspect normalized point for a unit outside the metric's dimension.

        Keeps the source value and unit unconverted; the curate step excludes
        ``INCOMPATIBLE`` points from stored channels.
        """
        return NormalizedPoint(
            job_id=raw.job_id,
            data_source_id=raw.data_source_id,
            acquisition_id=raw.acquisition_id,
            acquisition_source_segment_id=raw.acquisition_source_segment_id,
            row_index=raw.row_index,
            column_name=raw.column_name,
            measurement_type_id=measurement_type.id,
            measurement_type_version=measurement_type.current_version,
            metric_mapping_id=mapping.id,
            time_hours=raw.time_hours,
            ts_utc=raw.ts_utc,
            time_source=(raw.raw_metadata or {}).get("time_source", "export"),
            timezone=(raw.raw_metadata or {}).get("timestamp_timezone")
            if raw.ts_utc is not None
            else None,
            unit_id=source_unit.id,
            unit_resolution=UnitResolutionState.INCOMPATIBLE.value,
            original_unit_id=source_unit.id,
            value_numeric=raw.value_numeric,
            original_value=raw.value_numeric,
            value_condition=raw.value_condition,
            quality="suspect",
            norm_metadata={
                "unit_normalized": False,
                "code": UNIT_INCOMPATIBLE_CODE,
                "unit_normalization_error": (
                    f"unit {source_unit.symbol!r} shares no dimension with {target_unit.symbol!r}"
                ),
                "source_unit_symbol": source_unit.symbol,
                "target_unit_symbol": target_unit.symbol,
            },
        )

    def _normalize_raw_measurement(
        self,
        raw: ParsedPoint,
        mapping: MetricMapping,
        measurement_type: MeasurementType,
        timezone: str | None,
        resolver: UnitResolver,
        conversions: dict[str, ColumnConversion],
    ) -> NormalizedPoint:
        state = UnitResolutionState(mapping.unit_resolution)
        if state is UnitResolutionState.EXPLICIT_UNRESOLVED:
            return self._unresolved_normalized_point(raw, mapping, measurement_type)

        source_unit = None
        if state is UnitResolutionState.RESOLVED:
            source_unit = resolver.by_id(mapping.unit_id)
            if source_unit is None:
                # Do not fall through: that would silently adopt the metric default as the
                # source unit (#634).
                logger.error(
                    "Mapping %s is resolved to unit %s, which the catalog no longer holds",
                    mapping.id,
                    mapping.unit_id,
                )
                return self._unresolved_normalized_point(raw, mapping, measurement_type)

        target_unit, resolve_error = self._resolve_target_unit(
            measurement_type,
            source_unit,
            resolver,
        )
        normalized_value = raw.value_numeric
        normalized_unit_id = target_unit.id if target_unit is not None else None
        norm_metadata: dict[str, Any] | None = resolve_error
        # Record every metric-default adoption so points without a source unit remain traceable.
        if norm_metadata is None and source_unit is None and target_unit is not None:
            norm_metadata = {"unit_assumption": "metric_default"}

        if source_unit is not None and target_unit is not None and source_unit.id != target_unit.id:
            conversion = conversions.get(raw.column_name)
            if conversion is None:
                conversion = conversions[raw.column_name] = ColumnConversion(
                    source_unit, target_unit
                )
            if not conversion.compatible:
                return self._incompatible_normalized_point(
                    raw, mapping, measurement_type, source_unit, target_unit
                )
            if raw.value_numeric is not None:
                converted, norm_metadata = self._convert_normalized_value(raw, conversion)
                if converted is None:
                    normalized_unit_id = source_unit.id
                else:
                    normalized_value = converted

        normalization_failed = norm_metadata is not None and not norm_metadata.get(
            "unit_normalized", True
        )
        questionable = (raw.raw_metadata or {}).get("questionable")
        quality = "suspect" if normalization_failed or questionable else "good"
        flags = None
        if questionable:
            flags = [
                build_validation_flag(
                    rule="source_quality",
                    severity="warn",
                    message="Instrument marked this reading questionable",
                )
            ]

        return NormalizedPoint(
            job_id=raw.job_id,
            data_source_id=raw.data_source_id,
            acquisition_id=raw.acquisition_id,
            acquisition_source_segment_id=raw.acquisition_source_segment_id,
            row_index=raw.row_index,
            column_name=raw.column_name,
            measurement_type_id=measurement_type.id,
            measurement_type_version=measurement_type.current_version,
            metric_mapping_id=mapping.id,
            time_hours=raw.time_hours,
            ts_utc=raw.ts_utc,
            time_source=(raw.raw_metadata or {}).get("time_source", "export"),
            timezone=(raw.raw_metadata or {}).get("timestamp_timezone")
            if raw.ts_utc is not None
            else None,
            unit_id=normalized_unit_id,
            unit_resolution=state.value,
            original_unit_id=source_unit.id if source_unit is not None else None,
            value_numeric=normalized_value,
            original_value=raw.value_numeric,
            value_condition=raw.value_condition,
            quality=quality,
            validation_flags=flags,
            norm_metadata=norm_metadata,
        )

    def _convert_normalized_value(
        self,
        raw: ParsedPoint,
        conversion: ColumnConversion,
    ) -> tuple[float | None, dict[str, Any]]:
        """Convert a raw value into a same-dimension target unit.

        Caller must reject incompatible dimensions first. Only ``NonFiniteValueError`` is
        caught per row; catalog faults (cycles, missing base/factor) propagate to fail the job.

        Returns:
            ``(converted_value, provenance)``, or ``(None, error_metadata)`` when non-finite.
        """
        source_unit, target_unit = conversion.source, conversion.target
        try:
            converted = conversion.convert(raw.value_numeric)
        except NonFiniteValueError as exc:
            logger.warning(
                "Unable to normalize %s row %s (%s -> %s): %s",
                raw.column_name,
                raw.row_index,
                source_unit.symbol,
                target_unit.symbol,
                exc,
            )
            return None, {
                "unit_normalized": False,
                "code": UNIT_VALUE_NOT_FINITE_CODE,
                "unit_normalization_error": str(exc),
                "source_unit_symbol": source_unit.symbol,
                "target_unit_symbol": target_unit.symbol,
            }
        return converted, {
            "unit_normalized": True,
            "source_unit_symbol": source_unit.symbol,
            "target_unit_symbol": target_unit.symbol,
            "conversion_rule": conversion.rule,
        }

    def _step_intake(
        self,
        job: IngestionJob,
        file_path: str,
        data_source: DataSource,
    ) -> None:
        step = "intake"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()

        import os

        if not os.path.isfile(file_path):
            self._fail_step(
                job,
                step,
                "Source file not found",
                code="source_file_missing",
                context={"file_path": file_path},
            )
            raise FileNotFoundError(file_path)

        self._record_step(job, step, t0, {"file_path": file_path, "checksum": data_source.checksum})

    def _step_parse(
        self,
        job: IngestionJob,
        file_path: str,
        data_source_id: str,
        interpretation: SourceInterpretation | None = None,
    ) -> tuple[tuple[datetime | None, str | None], list[ParsedPoint]]:
        """Parse the source into in-memory points and return the run's pre-parse origin.

        Returns:
            ``((origin_ts_utc, origin_kind), parsed_points)``.
        """
        step = "parse"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()
        self._parsed_catalogue_epoch = read_catalog_epoch(self._db)

        data_source, run = self._source_and_run(data_source_id)
        parsed_origin = (run.origin_ts_utc, run.origin_kind)
        profile = interpretation or current_interpretation("timeseries", None)
        if is_current(profile):
            producer = record_producer(profile, run.origin_ts_utc, run.origin_kind)
            if isinstance(producer, (CSVProcessor, ProfiledTableProducer, Ambr250Producer)):
                upload = (
                    self._db.get(UploadedFile, data_source.uploaded_file_id)
                    if data_source.uploaded_file_id is not None
                    else None
                )
                producer.uploaded_at = upload.created_at if upload is not None else job.created_at
            result = producer.parse_to_raw(file_path, expected_checksum=data_source.checksum)
        else:
            result = unsupported_interpretation_result(profile)

        if not result["success"]:
            context = _naming_source(
                result.get("error_code"), result.get("error_context"), data_source_id
            )
            self._fail_step(
                job,
                step,
                result.get("error", "Parse failed"),
                code=result.get("error_code"),
                context=context,
            )
            raise CodedIngestionInputError(
                f"CSV parse failed: {result.get('error')}",
                code=result.get("error_code") or "csv_parse_invalid",
                context=context,
            )

        raw_records = result["raw_records"]
        source_uuid = UUID(str(data_source_id))
        segments = {}
        parsed_points: list[ParsedPoint] = []
        for rec in raw_records:
            channel = rec["column_name"]
            if channel not in segments:
                try:
                    segments[channel] = ensure_source_segment(
                        self._db,
                        data_source,
                        channel_key=channel,
                        channel_kind="parser_column",
                        coordinate_frame=rec["coordinate_frame"],
                        column_position=rec["column_position"],
                        time_column_position=rec["time_column_position"],
                        channel_descriptor=rec.get("channel_descriptor"),
                    )
                except ChannelTokenCollision as exc:
                    self._fail_step(job, step, str(exc), code=exc.code, context=exc.context)
                    raise CodedIngestionInputError(
                        str(exc), code=exc.code, context=exc.context
                    ) from exc
            segment = segments[channel]
            parsed_points.append(
                ParsedPoint(
                    job_id=job.id,
                    data_source_id=source_uuid,
                    acquisition_id=segment.acquisition_id,
                    acquisition_source_segment_id=segment.id,
                    row_index=rec["row_index"],
                    column_name=rec["column_name"],
                    time_raw=rec.get("time_raw"),
                    time_hours=rec["time_hours"],
                    ts_utc=rec.get("ts_utc"),
                    value_raw=rec.get("value_raw"),
                    value_numeric=rec.get("value_numeric"),
                    value_condition=rec["value_condition"],
                    unit_raw=rec.get("unit_raw"),
                    raw_metadata=rec["raw_metadata"],
                )
            )

        provenance = result["metadata"].get("origin_provenance")
        if provenance is not None:
            data_source.origin_provenance = DataSourceOriginProvenance(provenance)
        layout = result["metadata"].get("layout_signature")
        if layout is not None:
            data_source.layout_signature = layout
            data_source.layout_fingerprint = fingerprint_layout(layout)

        accounting = result["metadata"].get("accounting", {})
        variables = result["metadata"].get("variables", [])
        omitted = accounting.get("omitted_channels", [])
        missing_metrics: set[str] = set()
        if omitted:
            resolver = MetricResolver(self._db)
            missing_metrics = {
                metric.code
                for name in omitted
                if (metric := resolver.resolve(name).metric) is not None
            }
        self._record_step(
            job,
            step,
            t0,
            {
                "rows_parsed": len(raw_records),
                **(
                    {"omitted_channels": omitted, "omitted_metrics": sorted(missing_metrics)}
                    if omitted
                    else {}
                ),
                **{
                    k: accounting[k]
                    for k in ("excel_time_rows", "omissions", "source_marks", "clock_review")
                    if k in accounting
                },
                "total_rows": result["metadata"].get("total_rows", 0),
                "original_columns": result["metadata"].get("original_columns", []),
                "variables": variables,
                "origin_provenance": provenance,
                "origin_ts_utc": (
                    result["metadata"]["origin_ts_utc"].astimezone(UTC).isoformat()
                    if result["metadata"].get("origin_ts_utc") is not None
                    else None
                ),
                "origin_candidate_ts_utc": (
                    result["metadata"]["origin_candidate_ts_utc"].isoformat()
                    if result["metadata"].get("origin_candidate_ts_utc") is not None
                    else None
                ),
                "origin_rebased": False,
            },
        )
        return parsed_origin, parsed_points

    def _source_and_run(self, data_source_id: str) -> tuple[DataSource, Run]:
        data_source = self._db.get(DataSource, data_source_id)
        if data_source is None:
            raise ValueError(f"DataSource {data_source_id} not found")
        run = self._db.get(Run, data_source.run_id)
        if run is None:
            raise ValueError(f"Run {data_source.run_id} not found")
        return data_source, run

    def _step_normalize(
        self,
        job: IngestionJob,
        data_source_id: str,
        timezone: str | None,
        interpretation: SourceInterpretation,
        raw_rows: Sequence[ParsedPoint],
    ) -> list[NormalizedPoint]:
        step = "normalize"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()
        catalogue_epoch = (
            self._parsed_catalogue_epoch
            if self._parsed_catalogue_epoch is not None
            else read_catalog_epoch(self._db)
        )

        data_source, run = self._source_and_run(data_source_id)
        rules = self._channel_rules(job, step, data_source)
        producer = record_producer(interpretation, run.origin_ts_utc, run.origin_kind)
        schema_digest = (
            producer.specified_schema_digest
            if isinstance(producer, ProfiledTableProducer)
            else None
        )
        unit_resolver = load_unit_resolver(self._db)
        resolver = MetricResolver(self._db, unit_resolver)

        column_names = sorted({r.column_name for r in raw_rows})
        column_units = {r.column_name: r.unit_raw for r in raw_rows}
        self._column_labels = {name: producer.column_label(name) for name in column_names}
        mapping_cache: dict[str, MetricMapping] = {}
        gas_flow_stamps: dict[str, GasFlowStamp | None] = {}
        retained_mappings: dict[str, MetricMapping] = {}

        answers = (
            previous_answers(self._db, data_source, column_names)
            if isinstance(producer, CSVProcessor)
            else {}
        )
        bindings: dict[str, ColumnResolution | None] = {}
        keys, by_layout = reusable_layout_mappings(self._db, data_source, job, column_units)
        refused = set()
        for col_name in column_names:
            existing = (
                self._db.query(MetricMapping)
                .filter(
                    MetricMapping.data_source_id == data_source_id,
                    MetricMapping.column_name == col_name,
                    KEPT_MAPPING,
                )
                .with_for_update(of=MetricMapping)
                .populate_existing()
                .first()
            )
            if existing is not None:
                existing.column_layout = keys[col_name]
                mapping_cache[col_name] = existing
                retained_mappings[col_name] = existing
                continue

            unit_raw = column_units[col_name]
            if isinstance(producer, CSVProcessor):
                unit_raw = resolver.csv_unit(col_name, unit_raw)
            elif isinstance(producer, ProfiledTableProducer):
                unit_raw = profile_unit(producer, rules, col_name, unit_raw)
            try:
                column_units[col_name] = unit_raw
                bindings[col_name] = bind_channel(
                    self._db,
                    rules,
                    producer,
                    resolver,
                    unit_resolver,
                    col_name,
                    unit_raw,
                    source_header=(
                        producer.channel_header(col_name)
                        if isinstance(producer, ProfiledTableProducer)
                        else None
                    ),
                )
            except LayoutRefusal as exc:
                self._fail_step(job, step, str(exc), code=exc.code, context=exc.context)
                raise CodedIngestionInputError(
                    str(exc), code=exc.code, context=exc.context
                ) from exc
        review_collisions(
            bindings,
            producer,
            {m.measurement_type_id for m in retained_mappings.values() if m.measurement_type_id},
        )
        for col_name, resolved in bindings.items():
            if resolved is None:
                continue
            unit_raw = column_units[col_name]
            if resolved.binding_refused:
                refused.add(col_name)
            layout_key = keys[col_name]
            mapping = resolved.mapping(
                data_source_id,
                col_name,
                unit_raw,
                layout_key,
                by_layout.get(layout_key),
                answers.get((col_name, unit_raw)),
            )
            if mapping.is_confirmed:
                retained_mappings[col_name] = mapping
            self._db.add(mapping)
            mapping_cache[col_name] = mapping
            gas_flow_stamps[col_name] = resolved.gas_flow_stamp

        self._db.flush()

        profile_revisions = retained_profile_revisions(
            self._db, data_source.id, retained_mappings.values()
        )

        measurement_type_map = mapped_metrics(self._db, mapping_cache)
        gas_flow_stamps.update(
            recheck_retained_gas_flows(
                retained_mappings,
                measurement_type_map,
                unit_resolver,
                producer,
                self._column_labels,
                refused,
            )
        )

        unit_fingerprints = unit_evidence_fingerprints(self._db)
        reviewed_units = reviewed_column_units(
            mapping_cache, measurement_type_map, unit_resolver, unit_fingerprints
        )
        normalized_batch: list[NormalizedPoint] = []
        conversions: dict[str, ColumnConversion] = {}
        rows_skipped = 0
        rows_normalization_failed = 0
        unusable_unit_rows: Counter[tuple[str, str]] = Counter()
        first_row_at_instant: dict[tuple[UUID, UUID, datetime], ParsedPoint] = {}
        for raw in raw_rows:
            if raw.acquisition_id is None or raw.acquisition_source_segment_id is None:
                raise ValueError("A new normalized generation requires a recorded acquisition")
            mapping = mapping_cache.get(raw.column_name)
            if (
                mapping is None
                or mapping.ignore_reason is not None
                or (mapping.is_confirmed and mapping.measurement_type_id is None)
            ):
                rows_skipped += 1
                continue
            if mapping.measurement_type_id is None and raw.column_name not in refused:
                normalized_batch.append(self._unresolved_normalized_point(raw, mapping, None))
                continue
            measurement_type = measurement_type_map.get(mapping.measurement_type_id)
            if measurement_type is None:
                logger.warning(
                    "Skipping %s row %s because metric %s is missing",
                    raw.column_name,
                    raw.row_index,
                    mapping.measurement_type_id,
                )
                rows_skipped += 1
                continue

            if (
                raw.ts_utc is not None
                and (raw.raw_metadata or {}).get("time_source") != "projected"
            ):
                instant_key = (raw.acquisition_id, measurement_type.id, raw.ts_utc)
                previous = first_row_at_instant.get(instant_key)
                if previous is not None and (
                    not isinstance(producer, ProfiledTableProducer)
                    or previous.acquisition_source_segment_id != raw.acquisition_source_segment_id
                ):
                    self._fail_duplicate_metric_instant(job, step, previous, raw, measurement_type)
                first_row_at_instant[instant_key] = raw

            try:
                norm_row = self._normalize_raw_measurement(
                    raw,
                    mapping,
                    measurement_type,
                    timezone,
                    unit_resolver,
                    conversions,
                )
            except ConversionOverflowError as exc:
                self._refuse_unconvertible(
                    job,
                    step,
                    exc,
                    row_index=raw.row_index,
                    channel=self._column_labels[raw.column_name],
                    time=raw.time_raw,
                    value=raw.value_raw,
                )
            record_normalization_unit_evidence(
                norm_row,
                mapping,
                measurement_type,
                catalogue_fingerprint=unit_fingerprints[str(measurement_type.id)],
                reviewed_unit_pin=reviewed_units.get(raw.column_name),
                rules_revision_id=profile_revisions.get(mapping.id)
                or data_source.channel_rules_revision_id,
                specified_schema_digest=schema_digest,
                gas_flow_stamp=gas_flow_stamps.get(raw.column_name),
            )
            if norm_row.norm_metadata is not None and not norm_row.norm_metadata.get(
                "unit_normalized", True
            ):
                rows_normalization_failed += 1
            reason = UNIT_NOTICE_REASONS.get(norm_row.unit_resolution)
            if reason is not None:
                unusable_unit_rows[(raw.column_name, reason)] += 1
            normalized_batch.append(norm_row)

        norm_count = len(normalized_batch)
        self._check_catalogue_epoch(job, step, catalogue_epoch, "normalization")
        ignored_columns = {
            column_name: mapping.ignore_reason
            for column_name, mapping in sorted(mapping_cache.items())
            if mapping.ignore_reason is not None
        }
        unresolved_columns = sorted(
            column_name
            for column_name, mapping in mapping_cache.items()
            if mapping.measurement_type_id is None and mapping.ignore_reason is None
        )
        dismissed = [name for name in unresolved_columns if mapping_cache[name].is_confirmed]
        self._record_step(
            job,
            step,
            t0,
            {
                **({"dismissed_columns": dismissed} if dismissed else {}),
                "columns_resolved": len(mapping_cache),
                "columns_matched": (
                    len(mapping_cache) - len(unresolved_columns) - len(ignored_columns)
                ),
                "unresolved_columns": unresolved_columns,
                "ignored_columns": ignored_columns,
                "rows_normalized": norm_count,
                "rows_skipped": rows_skipped,
                "rows_normalization_failed": rows_normalization_failed,
                "resolution_status": resolution_status(mapping_cache, measurement_type_map),
                # Schema contract: read back by GET /runs/{id}/data and GET /ingestions/{job_id}.
                "unresolved_units": {
                    "row_count": sum(unusable_unit_rows.values()),
                    "columns": [
                        {
                            "column_name": column_name,
                            "unit_symbol": mapping_cache[column_name].unit_symbol_raw,
                            "row_count": row_count,
                            "reason": reason,
                        }
                        for (column_name, reason), row_count in sorted(unusable_unit_rows.items())
                    ],
                },
            },
        )
        return normalized_batch

    def _channel_rules(self, job: IngestionJob, step: str, data_source: DataSource) -> Rules:
        """Return the channel rules the source pins; a stale pin fails the job, never resolves."""
        rules = pinned_rules(self._db, data_source)
        stale = stale_rules(self._db, rules)
        if stale:
            context: dict[str, Any] = {"rules": stale}
            if data_source.channel_rules_revision_id is None:
                context["specified_schema"] = True
            message = "A channel rule pins a metric or unit the catalog has changed"
            self._fail_step(job, step, message, code=RULES_STALE, context=context)
            raise CodedIngestionInputError(message, code=RULES_STALE, context=context)
        return rules

    def _fail_duplicate_metric_instant(
        self,
        job: IngestionJob,
        step: str,
        first: ParsedPoint,
        second: ParsedPoint,
        measurement_type: MeasurementType,
    ) -> NoReturn:
        timestamp, acquisition_id = second.ts_utc, first.acquisition_id
        if timestamp is None or acquisition_id is None:
            raise ValueError("Duplicate metric instants require ts_utc and acquisition_id")
        error = DuplicateMetricInstantError(
            metric_code=measurement_type.code,
            ts_utc=timestamp,
            first_column_name=first.column_name,
            first_row_index=first.row_index,
            second_column_name=second.column_name,
            second_row_index=second.row_index,
            acquisition_id=acquisition_id,
        )
        self._fail_step(job, step, str(error), code=error.code, context=error.context)
        raise CodedIngestionInputError(
            f"CSV normalization failed: {error}",
            code=error.code,
            context=error.context,
        )

    def _step_validate(self, job: IngestionJob, norm_rows: Sequence[NormalizedPoint]) -> None:
        step = "validate"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()

        type_ids = {r.measurement_type_id for r in norm_rows}
        types = (
            self._db.query(MeasurementType).filter(MeasurementType.id.in_(type_ids)).all()
            if type_ids
            else []
        )
        type_map = {t.id: t for t in types}
        groups: dict[tuple[object, object, object, str], list[NormalizedPoint]] = {}
        for norm in norm_rows:
            if (
                norm.value_numeric is None
                or norm.unit_resolution == UnitResolutionState.EXPLICIT_UNRESOLVED
            ):
                continue
            if norm.acquisition_id is None:
                raise ValueError("A new quality evaluation requires a recorded acquisition")
            frame = (
                "absolute_utc"
                if norm.ts_utc is not None and norm.time_source != "projected"
                else "source_relative"
            )
            key = (norm.acquisition_id, norm.measurement_type_id, norm.unit_id, frame)
            groups.setdefault(key, []).append(norm)

        flagged = 0
        duplicate_groups: list[tuple[str, list[NormalizedPoint]]] = []
        engine = RuleEngine()
        for (_, measurement_type_id, _, frame), rows in groups.items():
            mt = type_map.get(measurement_type_id)
            if mt is None:
                continue

            sorted_rows = sorted(
                rows,
                key=lambda row: (row.time_hours is None, row.time_hours or 0.0),
            )
            points = RulePoints.of(
                [row.time_hours for row in sorted_rows],
                [row.value_numeric for row in sorted_rows],
            )
            row_flags = {
                p: list(row.validation_flags)
                for p, row in enumerate(sorted_rows)
                if row.validation_flags is not None
            }
            for evaluation in engine.evaluate(points, mt, mt.quality_rules):
                position = evaluation["point"]
                row = sorted_rows[position]
                flag = evaluation["flag"]
                row_flags.setdefault(position, []).append(flag)
                if evaluation["removes_reading"]:
                    row.quality = "suspect"

            # Not a configurable quality rule: the duplicate-timestamp contract applies to
            # every metric, and a metric's rule configuration must not switch it off.
            repeated = (
                duplicate_relative_time_groups(points.time_hours.tolist())
                if frame == "source_relative"
                else []
            )
            for positions in repeated:
                group = [sorted_rows[position] for position in positions]
                flag = build_validation_flag(
                    rule=DUPLICATE_TIMESTAMP_CODE,
                    severity="warn",
                    message="Another row reports this metric at the same relative time",
                    params={"row_count": len(group)},
                )
                for position in positions:
                    row_flags.setdefault(position, []).append(flag)
                    sorted_rows[position].quality = "suspect"
                duplicate_groups.append((mt.code, group))

            for position, flags in row_flags.items():
                sorted_rows[position].validation_flags = flags
            flagged += len(row_flags)

        duplicate_time_groups = self._duplicate_time_groups(duplicate_groups)
        self._db.flush()
        self._record_step(
            job,
            step,
            t0,
            {
                "rows_validated": len(norm_rows),
                "rows_flagged": flagged,
                # Schema contract: read back by GET /runs/{id}/data to avoid scanning
                # stored channels for duplicates.
                "duplicate_time": {
                    "row_count": sum(len(group["row_indexes"]) for group in duplicate_time_groups),
                    "groups": duplicate_time_groups[:DUPLICATE_TIME_DETAIL_LIMIT],
                },
            },
        )

    def _duplicate_time_groups(
        self,
        duplicate_groups: Sequence[tuple[str, list[NormalizedPoint]]],
    ) -> list[dict[str, Any]]:
        if not duplicate_groups:
            return []
        described = [
            {
                "metric": metric_code,
                "acquisition_id": str(group[0].acquisition_id),
                "time_hours": group[0].time_hours,
                "columns": sorted({row.column_name for row in group}),
                "row_indexes": sorted(row.row_index for row in group),
            }
            for metric_code, group in duplicate_groups
        ]
        described.sort(
            key=lambda group: (group["metric"], group["acquisition_id"], group["time_hours"])
        )
        return described

    def _step_curate(
        self,
        job: IngestionJob,
        run_id: str,
        timezone: str | None,
        data_source_id: str,
        workspace_id: UUID | None,
        norm_rows: Sequence[NormalizedPoint],
    ) -> None:
        step = "curate"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()

        if workspace_id is None:
            raise ValueError("Workspace snapshot is required for curation")

        curatable = [
            norm for norm in norm_rows if norm.unit_resolution != UnitResolutionState.INCOMPATIBLE
        ]

        type_ids = {n.measurement_type_id for n in curatable}
        types = (
            (self._db.query(MeasurementType).filter(MeasurementType.id.in_(type_ids)).all())
            if type_ids
            else []
        )
        type_map = {t.id: t for t in types}

        unit_ids = {n.unit_id for n in curatable if n.unit_id}
        units = (self._db.query(Unit).filter(Unit.id.in_(unit_ids)).all()) if unit_ids else []
        unit_map = {u.id: u.symbol for u in units}

        run_uuid = UUID(str(run_id))
        channel_points: list[ChannelPoint] = []
        resolver = None
        for norm in curatable:
            mt = type_map.get(norm.measurement_type_id)
            unit_symbol = (
                unit_map.get(norm.unit_id)
                if norm.unit_id
                else (norm.norm_metadata or {}).get("source_unit_symbol")
            )
            if norm.unit_resolution == UnitResolutionState.EXPLICIT_UNRESOLVED and mt is not None:
                resolver = resolver or load_unit_resolver(self._db)
                if mt.quantity_kind in GAS_FLOW_KINDS or resolver.is_gas_unit(mt.default_unit_id):
                    continue
            channel_points.append(
                ChannelPoint(
                    workspace_id=workspace_id,
                    run_id=run_uuid,
                    data_source_id=norm.data_source_id,
                    acquisition_id=norm.acquisition_id,
                    acquisition_source_segment_id=norm.acquisition_source_segment_id,
                    row_index=norm.row_index,
                    column_name=norm.column_name,
                    measurement_type_id=norm.measurement_type_id,
                    measurement_type_version=norm.measurement_type_version,
                    variable_name=mt.code
                    if mt is not None
                    else f"unmapped_{norm.acquisition_source_segment_id.hex}",
                    variable_display_name=self._column_labels.get(
                        norm.column_name, norm.column_name
                    ),
                    unit_symbol=unit_symbol,
                    unit_id=norm.unit_id,
                    source_unit_id=norm.original_unit_id,
                    unit_resolution=norm.unit_resolution,
                    unit_evidence=(norm.norm_metadata or {}).get(EVIDENCE_KEY),
                    metric_mapping_id=norm.metric_mapping_id,
                    time_hours=norm.time_hours,
                    ts_utc=norm.ts_utc,
                    time_source=norm.time_source,
                    timezone=norm.timezone,
                    value_numeric=norm.value_numeric,
                    original_value=norm.original_value,
                    value_condition=norm.value_condition,
                    quality=norm.quality,
                    validation_flags=norm.validation_flags,
                )
            )

        write_generation_channels(self._db, job.id, channel_points, instants_validated=True)
        self._record_step(job, step, t0, {"rows_curated": len(channel_points)})

    def _step_assay_ingest(
        self,
        job: IngestionJob,
        file_path: str,
        run_id: str,
        timezone: str | None,
        data_source_id: str,
        ctx: AuditContext,
        workspace_id: UUID | None = None,
        interpretation: SourceInterpretation | None = None,
        expected_checksum: str | None = None,
    ) -> None:
        step = "assay_ingest"
        t0 = time.monotonic()
        self._enter_step(job, step)
        self._db.flush()

        profile = interpretation or current_interpretation("assay", timezone)
        try:
            parsed = parse_assay_csv(
                file_path,
                profile,
                expected_checksum=expected_checksum,
            )
            source, _ = self._source_and_run(data_source_id)
            upload = (
                self._db.get(UploadedFile, source.uploaded_file_id)
                if source.uploaded_file_id is not None
                else None
            )
            clock = RecordingClock(
                b"", None, upload.created_at if upload is not None else job.created_at
            )
            for result in parsed.rows:
                if result.sample_ts_utc is not None:
                    clock.place(
                        ParsedTimestamp(
                            result.sample_ts_utc, result.timestamp_timezone, result.source_offset
                        ),
                        result.row_number,
                    )
        except (AssayCSVError, SourceFileError, LayoutRefusal) as exc:
            context = _naming_source(exc.code, exc.context, data_source_id)
            self._fail_step(job, step, str(exc), code=exc.code, context=context)
            raise CodedIngestionInputError(
                f"Assay CSV parse failed: {exc}",
                code=exc.code,
                context=context,
            ) from exc
        rows = parsed.rows
        summary = summarize_assay_csv(parsed)

        sample_metadata_by_code = resolve_sample_metadata(rows)
        frame = self._db.execute(
            select(Run.origin_ts_utc, Run.origin_kind).where(Run.id == run_id).with_for_update()
        ).one()
        catalogue_epoch = read_catalog_epoch(self._db)
        metrics_by_code, resolver = self._resolve_assay_lookups(rows)
        unit_fingerprints = unit_evidence_fingerprints(self._db)
        lock_assay_metrics(self._db, [metric.id for metric in metrics_by_code.values()])
        self._check_catalogue_epoch(job, step, catalogue_epoch, "assay conversion")
        try:
            refuse_incompatible_assay_units(
                rows,
                metrics_by_code=metrics_by_code,
                resolver=resolver,
                formulas=unit_fingerprints.formulas,
            )
        except AssayUnitIncompatibleError as exc:
            self._fail_step(job, step, str(exc), code=exc.code, context=exc.context)
            raise AssayRowResolutionError(str(exc), code=exc.code, context=exc.context) from exc

        origin = frame.origin_ts_utc
        origin_declared = frame.origin_kind == RunOriginKind.DECLARED
        segment = ensure_source_segment(
            self._db,
            source,
            channel_key=ASSAY_CHANNEL,
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
        )
        corrected = corrected_assays(self._db, run_id, data_source_id)
        conflicts: list[str] = []
        samples_by_code: dict[str, Sample] = {}
        samples_created = 0
        result_count = 0
        for row in rows:
            metric = metrics_by_code.get(row.analyte)
            if metric is None:
                message = f"Row {row.row_number}: unknown analyte code {row.analyte!r}"
                self._fail_step(
                    job,
                    step,
                    message,
                    code="unknown_analyte",
                    context={"row": row.row_number, "analyte": row.analyte},
                )
                raise AssayRowResolutionError(
                    message,
                    code="unknown_analyte",
                    context={"row": row.row_number, "analyte": row.analyte},
                )
            unit = resolver.resolve(row.unit).unit
            if unit is None:
                message = f"Row {row.row_number}: unknown unit symbol {row.unit!r}"
                self._fail_step(
                    job,
                    step,
                    message,
                    code="unknown_unit",
                    context={"row": row.row_number, "unit": row.unit},
                )
                raise AssayRowResolutionError(
                    message,
                    code="unknown_unit",
                    context={"row": row.row_number, "unit": row.unit},
                )

            sample = samples_by_code.get(row.sample_code)
            if sample is None:
                sample_metadata = sample_metadata_by_code[row.sample_code]
                sample = (
                    self._db.query(Sample)
                    .options(undefer(Sample.correction_history))
                    .filter(Sample.run_id == run_id, Sample.sample_code == row.sample_code)
                    .one_or_none()
                )
                reported = reported_sample_fields(self._db, sample, sample_metadata)
                try:
                    if sample is not None:
                        self._reconcile_assay_sample(
                            sample,
                            sample_metadata,
                            row.row_number,
                            data_source_id,
                            job,
                            ctx,
                            origin,
                            origin_declared,
                        )
                    else:
                        sample = create_imported_sample(
                            self._db,
                            run_id,
                            sample_metadata,
                            row.row_number,
                            origin,
                            origin_declared=origin_declared,
                            actor=ctx.actor_name,
                        )
                        samples_created += 1
                except AssaySampleRefused as exc:
                    self._fail_step(job, step, str(exc), code=exc.code, context=exc.context)
                    raise AssayRowResolutionError(
                        str(exc), code=exc.code, context=exc.context
                    ) from exc
                self._stage_sample_import(sample, job, data_source_id, reported)
                samples_by_code[row.sample_code] = sample

            correction = corrected.get((sample.id, metric.id, row.repeat_identity))
            if correction is not None:
                if matches_corrected_value(correction, row, unit.id):
                    apply_assay_quality_rules(correction, metric)
                    correction.ingestion_job_id = job.id
                else:
                    conflicts.append(f"{row.sample_code} / {row.analyte} (row {row.row_number})")
                continue

            result_metadata = {
                "source_row_number": row.row_number,
                "source_field": row.source_field,
            }
            if row.deviation_note is not None:
                result_metadata["deviation_note"] = row.deviation_note
            if row.measured_at is not None:
                result_metadata["measured_at"] = row.measured_at.isoformat()
            try:
                create_assay_result(
                    self._db,
                    workspace_id=workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=unit,
                    resolver=resolver,
                    catalogue_fingerprint=unit_fingerprints[str(metric.id)],
                    species_fingerprints=unit_fingerprints,
                    value_numeric=row.value,
                    value_text=row.value_text,
                    censoring=row.censoring,
                    method=row.method,
                    aliquot=row.aliquot,
                    injection=row.injection,
                    repeat_ordinal=row.repeat_ordinal,
                    preparation=row.preparation,
                    dilution_factor=row.dilution_factor,
                    quality=row.quality,
                    result_metadata=result_metadata,
                    data_source_id=data_source_id,
                    ingestion_job_id=job.id,
                    acquisition_source_segment=segment,
                )
            except ConversionOverflowError as exc:
                self._refuse_unconvertible(
                    job,
                    step,
                    exc,
                    row=row.row_number,
                    column=row.source_field,
                    value=repr(row.value),
                )
            result_count += 1

        if conflicts:
            code = "assay_corrected_result_conflict"
            message = corrected_assay_conflict_message(conflicts)
            context = {"corrected_results": conflicts}
            self._fail_step(job, step, message, code=code, context=context)
            raise AssayRowResolutionError(message, code=code, context=context)
        self._check_catalogue_epoch(job, step, catalogue_epoch, "assay conversion")
        stage_required_audit(
            self._db,
            ctx=ctx,
            action=AuditAction.INGEST,
            target_type=TargetType.INGESTION_JOB,
            target_id=str(job.id),
            after={
                "data_source_id": str(data_source_id),
                "run_id": str(run_id),
                "samples_created": samples_created,
                "assay_results_created": result_count,
            },
            workspace_id=workspace_id,
            idempotency_key=self._worker_event_key(job, "assay_generation"),
        )
        self._record_step(
            job,
            step,
            t0,
            {
                "rows_parsed": len(rows),
                **(
                    {
                        "omissions": parsed.omissions,
                        "omitted_metrics": sorted(
                            {
                                item["channel"]
                                for group in parsed.omissions
                                if group["code"] not in {"duplicate_sample", "sample_choice"}
                                for item in group["items"]
                            }
                        ),
                    }
                    if parsed.omissions
                    else {}
                ),
                **(
                    {"excel_time_rows": parsed.excel_time_rows}
                    if parsed.excel_time_rows is not None
                    else {}
                ),
                "samples_created": samples_created,
                "assay_results_created": result_count,
                "original_columns": summary["original_columns"],
                "source_checksum": parsed.checksum,
            },
        )

    def _stage_sample_import(
        self, sample: Sample, job: IngestionJob, data_source_id: str, reported: dict[str, Any]
    ) -> None:
        """Persist the association without transferring ownership of the physical sample."""
        self._db.add(
            SampleImport(
                reported=reported,
                sample_id=sample.id,
                data_source_id=data_source_id,
                ingestion_job_id=job.id,
            )
        )
        self._db.flush()

    def _reconcile_assay_sample(
        self,
        sample: Sample,
        metadata: ResolvedSampleMetadata,
        row_number: int,
        data_source_id: str,
        job: IngestionJob,
        ctx: AuditContext,
        origin: datetime | None,
        origin_declared: bool,
    ) -> None:
        before = sample_metadata_snapshot(sample)
        reconcile_assay_sample(
            self._db,
            sample,
            metadata,
            row_number,
            data_source_id,
            origin,
            origin_declared=origin_declared,
            actor=ctx.actor_name,
        )
        after = sample_metadata_snapshot(sample)
        if before != after:
            log_event(
                self._db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.SAMPLE,
                target_id=str(sample.id),
                before=before,
                after=after,
                workspace_id=self._job_workspace_id(job),
                idempotency_key=self._worker_event_key(job, f"sample_metadata:{sample.id}"),
            )

    def _check_catalogue_epoch(
        self, job: IngestionJob, step: str, expected: int, operation: str
    ) -> None:
        if read_catalog_epoch(self._db) != expected:
            message = f"Scientific catalog changed during {operation}"
            self._fail_step(job, step, message, code="scientific_catalogue_changed")
            raise CatalogueEpochChanged(message)

    def _resolve_assay_lookups(
        self,
        rows: Sequence[ParsedAssayRow],
    ) -> tuple[dict[str, MeasurementType], UnitResolver]:
        analyte_codes = {row.analyte for row in rows}
        metrics = (
            self._db.query(MeasurementType).filter(MeasurementType.code.in_(analyte_codes)).all()
            if analyte_codes
            else []
        )
        return {metric.code: metric for metric in metrics}, load_unit_resolver(self._db)

    def _resolve_file_path_for_data_source(self, data_source: DataSource) -> str:
        if data_source.uploaded_file_id is not None:
            uploaded_file = self._db.get(UploadedFile, data_source.uploaded_file_id)
            path = uploaded_file.file_path if uploaded_file is not None else None
            if path is not None and path != "":
                return str(resolve_upload_path(path))
        raise ValueError(f"Cannot determine file path for DataSource {data_source.id}")

    def reprocess(
        self,
        data_source_id: str,
        actor: str,
        ctx: AuditContext | None = None,
        job: IngestionJob | None = None,
        workspace_id: str | UUID | None = None,
    ) -> IngestionJob:
        """Re-run the source's persisted pipeline as an atomic replacement generation."""
        data_source = self._db.get(DataSource, data_source_id)
        if data_source is None:
            raise ValueError(f"DataSource {data_source_id} not found")
        if data_source.source_kind == DataSourceKind.ASSAY:
            return self.run_assay(
                file_path=self._resolve_file_path_for_data_source(data_source),
                data_source_id=data_source_id,
                run_id=str(data_source.run_id),
                timezone=stored_interpretation(data_source).timezone,
                actor=actor,
                ctx=ctx,
                job=job,
                workspace_id=workspace_id,
                replace=True,
            )
        ctx = ctx or AuditContext(actor_name=actor, source="system")

        file_path = self._resolve_file_path_for_data_source(data_source)

        run_id = str(data_source.run_id)
        resolved_workspace_id = self._validate_workspace_inputs(
            data_source,
            run_id,
            workspace_id,
        )

        # The stored interpretation, not run metadata or a newer parser default.
        interpretation = stored_interpretation(data_source)
        timezone = interpretation.timezone

        job, running_snapshot = self._transition_to_running(
            job,
            data_source_id,
            actor,
            ctx,
            resolved_workspace_id,
        )

        try:
            self._step_intake(job, file_path, data_source)
            self._reset_generation(job)

            self._db.query(MetricMapping).filter(
                MetricMapping.data_source_id == data_source_id,
                ~KEPT_MAPPING,
            ).delete(synchronize_session="fetch")

            self._db.flush()

            parsed_origin, parsed_points = self._step_parse(
                job, file_path, data_source_id, interpretation
            )
            norm_points = self._step_normalize(
                job, data_source_id, timezone, interpretation, parsed_points
            )
            self._step_validate(job, norm_points)
            self._step_curate(
                job,
                run_id,
                timezone,
                data_source_id,
                resolved_workspace_id,
                norm_points,
            )
            # Gate replacement on curated rows: replacing with an empty generation would
            # delete prior rows and corrections before the job fails (#706).
            self._require_curated_generation(job)
            self._lock_data_source_for_curation_replay(data_source.id)
            replay_actions = load_replay_actions(
                self._db,
                data_source=data_source,
            )
            self._replace_canonical_generation(job, data_source, ctx)
            self._replay_curation_actions(
                job,
                data_source,
                replay_actions,
                ctx,
            )
            self._publish_run_time_axis(job, data_source, parsed_origin)
            self._complete_job(job, ctx, running_snapshot)
        except Exception as exc:
            self._handle_pipeline_failure(job, ctx, running_snapshot, exc)
            raise

        return job

    def _require_curated_generation(self, job: IngestionJob) -> None:
        """Abort a reprocess whose staged generation curated no points.

        Must run before the replay lock and canonical replacement so rollback leaves
        the prior generation, mappings, corrections, and revision intact (#706).

        Raises:
            CodedIngestionInputError: When the generation holds no channel rows.
        """
        has_channels = self._db.scalar(
            select(
                select(MeasurementChannel.id)
                .where(MeasurementChannel.ingestion_job_id == job.id)
                .exists()
            )
        )
        if has_channels is True:
            return

        failure = self._empty_ingestion_failure(job) or self._unparsed_ingestion_failure(job)
        message, detail = failure
        self._fail_step(job, detail["step"], message, code=detail["code"], context=detail)
        raise CodedIngestionInputError(message, code=detail["code"], context=detail)

    def _unparsed_ingestion_failure(
        self,
        job: IngestionJob,
    ) -> tuple[str, dict[str, Any]]:
        details = job.step_details or {}
        parse = details.get("parse")
        if not isinstance(parse, dict):
            parse = {}
        return unparsed_failure(
            int(parse.get("total_rows") or 0),
            int(parse.get("rows_parsed") or 0),
            parse.get("original_columns") or [],
        )

    def _lock_data_source_for_curation_replay(self, data_source_id: UUID) -> None:
        """Serialize the correction snapshot with mutations of source-backed rows."""
        (
            self._db.query(DataSource)
            .filter(DataSource.id == data_source_id)
            .with_for_update(of=DataSource)
            .one()
        )

    def _replay_curation_actions(
        self,
        job: IngestionJob,
        data_source: DataSource,
        actions: Sequence[CurationAction],
        ctx: AuditContext,
    ) -> None:
        summary = replay_curation_actions(
            self._db,
            job=job,
            data_source=data_source,
            actions=actions,
            ctx=ctx,
        )
        details = dict(job.step_details or {})
        details["curation_replay"] = summary
        job.step_details = details
        self._db.flush()

    def _replace_canonical_generation(
        self,
        job: IngestionJob,
        data_source: DataSource,
        ctx: AuditContext,
    ) -> None:
        """Supersede older source generations; call only after the new generation is complete."""
        if data_source.source_kind == "assay":
            replace_assay_generation(self._db, data_source, job.id, ctx)
        else:
            capture_superseded_generation_snapshots(
                self._db,
                data_source=data_source,
                replacing_job_id=job.id,
            )
        self._db.query(MeasurementChannel).filter(
            MeasurementChannel.data_source_id == data_source.id,
            MeasurementChannel.ingestion_job_id != job.id,
        ).delete(synchronize_session=False)
        replaced = self._db.scalars(
            select(IngestionJob).where(
                IngestionJob.data_source_id == data_source.id,
                IngestionJob.id != job.id,
                INGESTION_SUPERSEDABLE.sql(IngestionJob.status),
            )
        ).all()
        for replaced_job in replaced:
            before = self._job_audit_snapshot(replaced_job)
            event_key = self._worker_event_key(replaced_job, "superseded")
            moved = transition(
                self._db,
                INGESTION_JOB,
                IngestionJob.status,
                where=IngestionJob.id == replaced_job.id,
                source=replaced_job.status,
                target=IngestionJobStatus.SUPERSEDED,
                actor=IngestionActor.PIPELINE,
            )
            if moved is None:
                continue
            log_event(
                self._db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.INGESTION_JOB,
                target_id=before["id"],
                before=before,
                after=before | {key: value for key, value in moved.after.items() if key in before},
                workspace_id=data_source.workspace_id,
                idempotency_key=event_key,
            )
        self._db.flush()

    def _publish_run_time_axis(
        self,
        job: IngestionJob,
        data_source: DataSource,
        parsed_origin: tuple[datetime | None, str | None],
    ) -> None:
        try:
            publish_ingestion_time_frame(self._db, job, data_source, parsed_origin)
        except (RunOriginChanged, RunOriginHoursDisagree) as exc:
            self._fail_step(job, "parse", str(exc), code=exc.code, context=exc.context)
            raise

    def _find_completed_job(self, data_source: DataSource) -> IngestionJob | None:
        """Return an existing completed job for ``data_source``, or None if it has no checksum."""
        if data_source.checksum is None or data_source.checksum == "":
            return None
        return (
            self._db.query(IngestionJob)
            .filter(
                IngestionJob.data_source_id == str(data_source.id),
                IngestionJob.status == "completed",
            )
            .first()
        )

    def _record_step(
        self,
        job: IngestionJob,
        step: str,
        t0: float,
        details: dict[str, Any],
    ) -> None:
        elapsed = time.monotonic() - t0
        step_info = {
            **details,
            "elapsed_seconds": round(elapsed, 4),
        }
        if performance_timing_enabled():
            step_info.update(process_memory_bytes())
        # Reassign rather than mutate in place: SQLAlchemy does not detect in-place JSONB changes.
        updated = dict(job.step_details or {})
        updated[step] = step_info
        job.step_details = updated
        self._db.flush()
        self._publish_progress(job)

    def _refuse_unconvertible(
        self, job: IngestionJob, step: str, exc: ConversionOverflowError, **cell: object
    ) -> NoReturn:
        context = {
            **cell,
            "field": "value",
            "unit": exc.from_symbol,
            "canonical_unit": exc.to_symbol,
        }
        self._fail_step(job, step, str(exc), code=NON_FINITE_VALUE, context=context)
        raise CodedIngestionInputError(str(exc), code=NON_FINITE_VALUE, context=context) from exc

    def _fail_step(
        self,
        job: IngestionJob,
        step: str,
        message: str,
        *,
        code: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        job.error_message = f"Step '{step}' failed: {message}"
        error_detail: dict[str, Any] = {"step": step, "message": message}
        if code is not None:
            error_detail["code"] = code
        if context is not None and context:
            error_detail.update(context)
        job.error_detail = error_detail
        self._db.flush()
