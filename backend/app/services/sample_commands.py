"""Manual sample and assay-result commands, staged for the scoped command runner."""

from datetime import UTC
from typing import Any
from uuid import UUID

from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.clock import database_now
from app.core.commands import assert_record_revision
from app.core.digests import ASCII_COMPACT, canonical_bytes
from app.core.elapsed import project_instant
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AssayResult,
    AuditAction,
    MeasurementType,
    Run,
    Sample,
    TargetType,
    Unit,
)
from app.schemas.samples import (
    AssayResultCorrectRequest,
    AssayResultCreateRequest,
    SampleCorrectRequest,
    SampleCreateRequest,
)
from app.services.assay_reads import assay_value_snapshot
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_frame_hours import hours_on_origin
from app.services.sample_writes import (
    convert_assay_value,
    lock_assay_metrics,
    withdrawal_kind_origin,
)
from app.services.sample_writes import (
    create_assay_result as write_assay_result,
)
from app.services.sample_writes import (
    create_sample as write_sample,
)
from app.services.scientific_catalog import (
    CatalogueEpochChanged,
    fence_catalog_epoch,
    read_catalog_epoch,
    unit_evidence_fingerprints,
)
from app.services.scientific_eligibility import EVIDENCE_KEY, REVIEW_KEY, UnitFingerprints
from app.services.species_conversion import Formulas
from app.services.unit_resolution import UnitResolver, load_unit_resolver

ASSAY_RESULT_EXISTS = "assay_result_exists"


class SampleCodeExists(Refusal):
    """The run already has a sample with this code."""

    def __init__(self, sample_code: str) -> None:
        super().__init__(
            RefusalKind.CONFLICT,
            "sample_code_exists",
            message=f"Sample code '{sample_code}' already exists for this run",
            sample_code=sample_code,
        )


def visible_sample(db: Session, workspace_id: UUID, sample_id: UUID) -> Sample:
    """Return the sample whose run is inside the workspace, or the generic not-found refusal."""
    sample = (
        db.query(Sample)
        .join(Run, Sample.run_id == Run.id)
        .filter(Run.workspace_id == workspace_id, Sample.id == sample_id)
        .populate_existing()
        .first()
    )
    if sample is None:
        raise workspace_not_found()
    return sample


def visible_assay_result(db: Session, workspace_id: UUID, result_id: UUID) -> AssayResult:
    """Return the assay result whose run is inside the workspace."""
    result = (
        db.query(AssayResult)
        .join(Run, AssayResult.run_id == Run.id)
        .filter(Run.workspace_id == workspace_id, AssayResult.id == result_id)
        .populate_existing()
        .first()
    )
    if result is None:
        raise workspace_not_found()
    return result


def _changed(
    db: Session, run: Run, kind: str, result_id: UUID, *, status_code: int = 201
) -> CommandResult:
    (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return CommandResult(
        status_code=status_code,
        result_kind=kind,
        result_id=result_id,
        record_revision=revision.data_revision,
        context_revision=None,
    )


def create_sample(
    db: Session, context: CommandContext, run_id: UUID, payload: SampleCreateRequest
) -> CommandResult:
    """Create one manual sample on the locked run and bump the run's data revision.

    Raises:
        SampleCodeExists: The run already has a sample with this code.
        ElapsedHoursDisagree: The supplied hours disagree with the timestamp.
    """
    run = locked_run(db, context, run_id)
    if payload.withdrawal_kind is not None or context.request.precondition is not None:
        assert_record_revision("run", run.id, run.data_revision, context.request.precondition)
    duplicate = (
        db.query(Sample.id)
        .filter(Sample.run_id == run.id, Sample.sample_code == payload.sample_code)
        .first()
    )
    if duplicate is not None:
        raise SampleCodeExists(payload.sample_code)
    sample = write_sample(
        db,
        actor=context.audit.actor_name,
        run_id=run.id,
        run_origin=run.origin_ts_utc,
        sample_code=payload.sample_code,
        sample_name=payload.sample_name,
        sample_time_hours=payload.sample_time_hours,
        sample_ts_utc=payload.sample_ts_utc,
        sample_ts_raw=payload.sample_ts_raw,
        timezone=payload.timezone,
        time_source=payload.time_source,
        source_type=payload.source_type,
        phase_label=payload.phase_label,
        volume_ml=payload.volume_ml,
        withdrawal_kind=payload.withdrawal_kind,
        storage_condition=payload.storage_condition.model_dump()
        if payload.storage_condition
        else None,
        metadata=payload.metadata,
    )
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.SAMPLE,
        target_id=str(sample.id),
        after={
            "run_id": str(run.id),
            "sample_code": sample.sample_code,
            "sample_time_hours": sample.sample_time_hours,
            "time_source": sample.time_source,
            "volume_ml": sample.volume_ml,
            "withdrawal_kind": sample.withdrawal_kind,
            "kind_origin": sample.kind_origin,
            "storage_condition": sample.storage_condition,
        },
        workspace_id=run.workspace_id,
    )
    return _changed(db, run, "sample", sample.id)


def _measurement_type(db: Session, code: str) -> MeasurementType:
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if metric is None:
        raise Refusal(
            RefusalKind.INVALID,
            "unknown_metric",
            message=f"Unknown measurement type code: {code}",
            metric=code,
        )
    return metric


def _unit(
    metric: MeasurementType,
    resolver: UnitResolver,
    formulas: Formulas,
    *,
    unit_id: UUID | None,
    unit_symbol: str | None = None,
) -> Unit:
    if unit_id is not None:
        unit = resolver.binding_by_id(unit_id)
        supplied = str(unit_id)
    else:
        unit = resolver.resolve(unit_symbol).unit
        supplied = unit_symbol
    if unit is None:
        accepted = resolver.accepted_symbols(metric, formulas)
        raise Refusal(
            RefusalKind.INVALID,
            "unknown_unit",
            message=(
                f"Unknown unit {supplied!r}. Units accepted for {metric.name}: "
                f"{', '.join(accepted)}"
            ),
            unit=supplied,
            accepted_units=accepted,
        )
    return unit


def _assay_catalogue(db: Session, epoch: int) -> tuple[UnitResolver, UnitFingerprints]:
    resolver = load_unit_resolver(db)
    fingerprints = unit_evidence_fingerprints(db)
    if read_catalog_epoch(db) != epoch:
        raise CatalogueEpochChanged("Scientific catalog changed during assay conversion")
    return resolver, fingerprints


def _refuse_duplicate_manual_assay(
    db: Session, sample: Sample, metric_id: UUID, method: str | None
) -> None:
    existing_id = db.scalar(
        select(AssayResult.id)
        .where(
            AssayResult.run_id == sample.run_id,
            AssayResult.sample_id == sample.id,
            AssayResult.measurement_type_id == metric_id,
            AssayResult.data_source_id.is_(None),
            AssayResult.ingestion_job_id.is_(None),
            AssayResult.acquisition_source_segment_id.is_(None),
            AssayResult.measurement_id.is_(None),
            func.public.fermplot_manual_assay_method_key(AssayResult.method)
            == func.public.fermplot_manual_assay_method_key(method),
        )
        .order_by(AssayResult.created_at, AssayResult.id)
        .limit(1)
    )
    if existing_id is not None:
        raise Refusal(
            RefusalKind.CONFLICT,
            ASSAY_RESULT_EXISTS,
            message="An assay result already exists for this sample, analyte, and method.",
            existing_result_id=str(existing_id),
        )


def create_assay_result(
    db: Session, context: CommandContext, sample_id: UUID, payload: AssayResultCreateRequest
) -> CommandResult:
    """Create one offline assay result on the sample's locked run and bump its data revision.

    Raises:
        Refusal: 422 for an unknown metric code or unit, 409 for a probable duplicate.
        AssayUnitIncompatibleError: The unit converts to the analyte's unit neither
            through the unit tree nor through its species.
        CatalogueEpochChanged: The catalogue changed during conversion; nothing is kept.
    """
    sample = visible_sample(db, context.workspace_id, sample_id)
    run = locked_run(db, context, sample.run_id)
    catalogue_epoch = read_catalog_epoch(db)
    metric = _measurement_type(db, payload.measurement_type_code)
    if not payload.add_repeat:
        _refuse_duplicate_manual_assay(db, sample, metric.id, payload.method)
    resolver, fingerprints = _assay_catalogue(db, catalogue_epoch)
    unit = _unit(
        metric,
        resolver,
        fingerprints.formulas,
        unit_id=payload.unit_id,
        unit_symbol=payload.unit_symbol,
    )
    lock_assay_metrics(db, [metric.id])
    result_metadata = dict(payload.metadata) if payload.metadata is not None else {}
    if payload.note is not None:
        result_metadata["note"] = payload.note
    result = write_assay_result(
        db,
        workspace_id=run.workspace_id,
        sample=sample,
        metric=metric,
        unit=unit,
        resolver=resolver,
        catalogue_fingerprint=fingerprints[str(metric.id)],
        species_fingerprints=fingerprints,
        value_numeric=payload.value_numeric,
        value_text=payload.value_text,
        value_json=payload.value_json,
        method=payload.method,
        preparation=payload.preparation,
        dilution_factor=payload.dilution_factor,
        quality=payload.quality,
        result_metadata=result_metadata or None,
    )
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.ASSAY_RESULT,
        target_id=str(result.id),
        after={
            "sample_id": str(sample.id),
            "run_id": str(sample.run_id),
            "measurement_type_id": str(metric.id),
            "metric_code": metric.code,
            "unit_id": str(unit.id),
        },
        workspace_id=run.workspace_id,
    )
    created = _changed(db, run, "assay_result", result.id)
    fence_catalog_epoch(db, catalogue_epoch)
    return created


def _record_correction(
    db: Session,
    context: CommandContext,
    run: Run,
    target: Sample | AssayResult,
    kind: TargetType,
    reason: str,
    before: dict[str, Any],
    after: dict[str, Any],
) -> CommandResult:
    changed = _changed(db, run, kind.value, target.id, status_code=200)
    evidence = {
        "actor": context.audit.actor_name,
        "actor_principal_id": str(context.actor.id),
        "corrected_at": database_now(db).isoformat(),
        "data_revision": str(changed.record_revision),
        "reason": reason,
        "before": before,
        "after": after,
    }
    target.correction_history = [*target.correction_history, evidence]
    stage_required_audit(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=kind,
        target_id=str(target.id),
        before=before,
        after={**after, "reason": reason, "data_revision": changed.record_revision},
        workspace_id=run.workspace_id,
    )
    return changed


def _sample_time(sample: Sample) -> dict[str, Any]:
    return {
        "sample_time_hours": sample.sample_time_hours,
        "sample_ts_utc": sample.sample_ts_utc.isoformat() if sample.sample_ts_utc else None,
        "sample_ts_raw": sample.sample_ts_raw,
        "timezone": sample.timezone,
        "time_source": sample.time_source,
    }


def correct_sample(
    db: Session, context: CommandContext, sample_id: UUID, payload: SampleCorrectRequest
) -> CommandResult:
    """Correct a sample on the locked run and keep the correction evidence."""
    run = locked_run(db, context, visible_sample(db, context.workspace_id, sample_id).run_id)
    sample = visible_sample(db, context.workspace_id, sample_id)
    if payload.withdrawal_kind is not None or context.request.precondition is not None:
        assert_record_revision("run", run.id, run.data_revision, context.request.precondition)
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if payload.sample_time_hours is not None or payload.sample_ts_utc is not None:
        timestamp = payload.sample_ts_utc
        if timestamp is not None:
            timestamp = (
                timestamp.replace(tzinfo=UTC)
                if timestamp.tzinfo is None
                else timestamp.astimezone(UTC)
            )
        hours = hours_on_origin(
            "sample_time_hours", timestamp, run.origin_ts_utc, payload.sample_time_hours
        )
        if hours != sample.sample_time_hours or (
            timestamp is not None and timestamp != sample.sample_ts_utc
        ):
            if timestamp is None and run.origin_ts_utc is not None and hours is not None:
                try:
                    timestamp = project_instant(hours, run.origin_ts_utc)
                except OverflowError as exc:
                    raise Refusal(
                        RefusalKind.INVALID,
                        "sample_time_out_of_range",
                        message="Collection hours are outside the timestamp range on this run",
                        field="sample_time_hours",
                    ) from exc
            before.update(_sample_time(sample))
            sample.sample_time_hours = hours
            sample.sample_ts_utc = timestamp
            sample.sample_ts_raw = sample.timezone = None
            sample.time_source = "manual"
            after.update(_sample_time(sample))
    if payload.volume_ml is not None and payload.volume_ml != sample.volume_ml:
        before["volume_ml"] = sample.volume_ml
        sample.volume_ml = after["volume_ml"] = payload.volume_ml
    kind = payload.withdrawal_kind
    if kind is not None and (
        kind != sample.withdrawal_kind or sample.kind_origin["kind"] != "person"
    ):
        before.update(withdrawal_kind=sample.withdrawal_kind, kind_origin=sample.kind_origin)
        sample.withdrawal_kind = kind
        sample.kind_origin = withdrawal_kind_origin(kind, context.audit.actor_name)
        after.update(withdrawal_kind=kind, kind_origin=sample.kind_origin)
    if payload.storage_condition is not MISSING:
        storage = payload.storage_condition.model_dump() if payload.storage_condition else None
        if storage != sample.storage_condition:
            before["storage_condition"] = sample.storage_condition
            sample.storage_condition = after["storage_condition"] = storage
    if not after:
        return CommandResult(200, "sample", sample.id, run.data_revision, None)
    return _record_correction(
        db, context, run, sample, TargetType.SAMPLE, payload.reason, before, after
    )


def correct_assay_result(
    db: Session, context: CommandContext, result_id: UUID, payload: AssayResultCorrectRequest
) -> CommandResult:
    """Replace an independent assay value and refresh its canonical evidence on the locked run."""
    visible = visible_assay_result(db, context.workspace_id, result_id)
    run = locked_run(db, context, visible.run_id)
    result = visible_assay_result(db, context.workspace_id, result_id)
    if (
        result.measurement_id is not None
        or (result.observation_origin or {}).get("kind") == "source_cell"
    ):
        raise Refusal(
            RefusalKind.INVALID,
            "assay_projection",
            message="Correct the source reading for this assay projection",
        )
    if (
        payload.value_numeric == result.value_numeric
        and payload.value_text == result.value_text
        and canonical_bytes(payload.value_json, ASCII_COMPACT)
        == canonical_bytes(result.value_json, ASCII_COMPACT)
    ):
        return CommandResult(200, "assay_result", result.id, run.data_revision, None)
    epoch = read_catalog_epoch(db)
    metric = db.get_one(
        MeasurementType,
        result.measurement_type_id,
        populate_existing=True,
    )
    resolver, fingerprints = _assay_catalogue(db, epoch)
    unit = (
        _unit(metric, resolver, fingerprints.formulas, unit_id=result.unit_id)
        if result.unit_id is not None
        else None
    )
    lock_assay_metrics(db, [metric.id])
    db.refresh(result)
    before = assay_value_snapshot(result)
    canonical_unit_id = result.canonical_unit_id
    result.value_numeric, result.value_text, result.value_json = (
        payload.value_numeric,
        payload.value_text,
        payload.value_json,
    )
    if payload.value_numeric is None:
        result.censoring = None
    result.result_metadata = {
        key: value
        for key, value in (result.result_metadata or {}).items()
        if key not in (EVIDENCE_KEY, REVIEW_KEY)
    }
    convert_assay_value(result, metric, unit, resolver, fingerprints[str(metric.id)], fingerprints)
    if REVIEW_KEY in before and result.canonical_unit_id == canonical_unit_id:
        result.result_metadata = {**(result.result_metadata or {}), REVIEW_KEY: before[REVIEW_KEY]}
    changed = _record_correction(
        db,
        context,
        run,
        result,
        TargetType.ASSAY_RESULT,
        payload.reason,
        before,
        assay_value_snapshot(result),
    )
    fence_catalog_epoch(db, epoch)
    return changed
