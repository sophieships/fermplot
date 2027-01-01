"""Count the inputs and retained outputs affected by a source change."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisRun,
    ArtifactDependency,
    ArtifactMaterialization,
    AssayResult,
    CurationAction,
    DataSource,
    DataSourceKind,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    Note,
    ReportPublication,
    ReportPublicationItem,
    Run,
    RunEvent,
    Sample,
    SampleImport,
    SourceClockAlignment,
)
from app.schemas.gas_specs import gas_inputs
from app.schemas.source_changes import SourceImpact
from app.services.ingestion_pipeline import KEPT_MAPPING
from app.services.run_gas_sources import acquisition_for, find_gas_source


def _gas_bindings(db: Session, run: Run, source: DataSource) -> list[str]:
    declaration = find_gas_source(db, run.workspace_id, run.id)
    if declaration is None:
        return []
    affected = []
    for field, item in gas_inputs(declaration.gas).items():
        given = item.spec_input
        acquisition = acquisition_for(given, field, run.id)
        channels = select(MeasurementChannel.id).where(
            MeasurementChannel.data_source_id == source.id,
            MeasurementChannel.measurement_type_id == given.metric_id,
        )
        if acquisition is not None:
            channels = channels.where(MeasurementChannel.acquisition_id == acquisition)
        if db.scalar(select(channels.exists())) is True:
            affected.append(field)
    return affected


def live_metrics(db: Session, run: Run) -> set[str]:
    return set(
        db.scalars(
            select(MeasurementType.code).where(
                MeasurementType.id.in_(
                    select(MeasurementChannel.measurement_type_id)
                    .where(MeasurementChannel.run_id == run.id)
                    .union(
                        select(AssayResult.measurement_type_id).where(AssayResult.run_id == run.id)
                    )
                )
            )
        )
    )


def sample_count(db: Session, run: Run) -> int:
    return db.query(Sample).filter(Sample.run_id == run.id).count()


def source_impact(db: Session, run: Run, source: DataSource) -> SourceImpact:
    points = db.query(MeasurementPointOverride).filter(
        MeasurementPointOverride.data_source_id == source.id
    )
    results = db.query(AssayResult).filter(AssayResult.data_source_id == source.id)
    sample_corrections, endpoint_readings = db.execute(
        select(
            func.count().filter(Sample.correction_history != []),
            func.coalesce(func.sum(func.jsonb_array_length(SampleImport.endpoint_readings)), 0),
        )
        .select_from(Sample)
        .join(SampleImport, Sample.id == SampleImport.sample_id)
        .where(SampleImport.data_source_id == source.id)
    ).one()
    channel_readings = db.scalar(
        select(func.sum(MeasurementChannel.point_count)).where(
            MeasurementChannel.data_source_id == source.id
        )
    )
    manifests = select(ArtifactDependency.manifest_id).where(ArtifactDependency.run_id == run.id)
    reports = db.scalars(
        select(ReportPublication)
        .where(
            ReportPublication.workspace_id == run.workspace_id,
            ReportPublication.id.in_(
                select(ReportPublicationItem.publication_id).where(
                    ReportPublicationItem.input_manifest_id.in_(manifests)
                )
            ),
        )
        .order_by(ReportPublication.id)
    )
    events = (
        db.query(RunEvent).filter(
            RunEvent.run_id == run.id,
            RunEvent.import_source["filename"].as_string() == source.source_name,
        )
        if source.source_kind == DataSourceKind.EVENTS
        else None
    )
    return SourceImpact(
        run_name=run.name,
        filename=source.source_name,
        revision=str(run.data_revision),
        readings=(channel_readings or 0) + endpoint_readings,
        samples=0,
        events=events.count() if events is not None else 0,
        pins=db.query(Note)
        .filter(Note.data_source_id == source.id, Note.text.is_not(None))
        .count(),
        results=results.count(),
        empty_metrics=[],
        notes=db.query(CurationAction)
        .filter(
            CurationAction.workspace_id == run.workspace_id,
            CurationAction.action_type == "add_deviation_note",
            CurationAction.status == "applied",
            CurationAction.target_identity.contains(
                [{"primary": {"data_source_id": str(source.id)}}]
            ),
        )
        .count(),
        mappings=db.query(MetricMapping)
        .filter(MetricMapping.data_source_id == source.id, KEPT_MAPPING)
        .count(),
        alignments=db.query(SourceClockAlignment)
        .filter(SourceClockAlignment.data_source_id == source.id)
        .count(),
        gas_bindings=_gas_bindings(db, run, source),
        corrections=(
            points.filter(MeasurementPointOverride.value.is_not(None)).count()
            + results.filter(AssayResult.correction_history != []).count()
            + sample_corrections
            + (
                events.filter(RunEvent.import_source["edited"].as_boolean()).count()
                if events is not None
                else 0
            )
        ),
        exclusions=points.filter(MeasurementPointOverride.quality.is_not(None)).count(),
        retained_results=db.query(AnalysisRun)
        .filter(AnalysisRun.run_id == run.id, AnalysisRun.input_manifest_id.is_not(None))
        .count()
        + db.query(ArtifactMaterialization)
        .filter(
            ArtifactMaterialization.workspace_id == run.workspace_id,
            ArtifactMaterialization.input_manifest_id.in_(manifests),
        )
        .count(),
        reports=[f"{report.title} (edition {report.edition_number})" for report in reports],
        origin_before=run.origin_ts_utc,
        origin_after=None,
    )
