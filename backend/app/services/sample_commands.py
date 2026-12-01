"""Manual sample and assay-result commands, staged for the scoped command runner."""

from uuid import UUID

from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, MeasurementType, Run, Sample, TargetType, Unit
from app.schemas.samples import AssayResultCreateRequest, SampleCreateRequest
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_commands import locked_run
from app.services.run_data_revisions import bump_run_data_revisions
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
from app.services.species_conversion import Formulas
from app.services.unit_resolution import UnitResolver, load_unit_resolver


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
        .first()
    )
    if sample is None:
        raise workspace_not_found()
    return sample


def _created(db: Session, run: Run, kind: str, result_id: UUID) -> CommandResult:
    (revision,) = bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
    return CommandResult(
        status_code=201,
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
    duplicate = (
        db.query(Sample.id)
        .filter(Sample.run_id == run.id, Sample.sample_code == payload.sample_code)
        .first()
    )
    if duplicate is not None:
        raise SampleCodeExists(payload.sample_code)
    sample = write_sample(
        db,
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
        },
        workspace_id=run.workspace_id,
    )
    return _created(db, run, "sample", sample.id)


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
    payload: AssayResultCreateRequest,
    metric: MeasurementType,
    resolver: UnitResolver,
    formulas: Formulas,
) -> Unit:
    if payload.unit_id is not None:
        unit = resolver.binding_by_id(payload.unit_id)
        supplied = str(payload.unit_id)
    else:
        unit = resolver.resolve(payload.unit_symbol).unit
        supplied = payload.unit_symbol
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


def create_assay_result(
    db: Session, context: CommandContext, sample_id: UUID, payload: AssayResultCreateRequest
) -> CommandResult:
    """Create one offline assay result on the sample's locked run and bump its data revision.

    Raises:
        Refusal: 422 for an unknown metric code or unit.
        AssayUnitIncompatibleError: The unit converts to the analyte's unit neither
            through the unit tree nor through its species.
        CatalogueEpochChanged: The catalogue changed during conversion; nothing is kept.
    """
    sample = visible_sample(db, context.workspace_id, sample_id)
    run = locked_run(db, context, sample.run_id)
    catalogue_epoch = read_catalog_epoch(db)
    metric = _measurement_type(db, payload.measurement_type_code)
    resolver = load_unit_resolver(db)
    fingerprints = unit_evidence_fingerprints(db)
    if read_catalog_epoch(db) != catalogue_epoch:
        raise CatalogueEpochChanged("Scientific catalog changed during assay conversion")
    unit = _unit(payload, metric, resolver, fingerprints.formulas)
    result_metadata = dict(payload.metadata) if payload.metadata else {}
    if payload.note:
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
    created = _created(db, run, "assay_result", result.id)
    fence_catalog_epoch(db, catalogue_epoch)
    return created
