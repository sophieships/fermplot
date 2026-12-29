"""Workspace metadata, vessels, and referenced global catalog export builder."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AssayResult,
    ExperimentResponseSpecVersion,
    FactorDefinitionVersion,
    MeasurementChannel,
    MeasurementType,
    Run,
    RunCalibration,
    RunSolution,
    RunSolutionAddition,
    RunSolutionLine,
    RunVolumeSource,
    Unit,
    Vessel,
    Workspace,
)
from app.portable.fermplot.workspace_bundle_models import (
    CatalogMeasurementTypeRecord,
    CatalogUnitRecord,
    VesselRecord,
    WorkspaceCatalogSnapshot,
    WorkspaceInfo,
    WorkspaceMeta,
)


def _collect_referenced_catalog(
    db: Session,
    workspace_id: UUID,
) -> WorkspaceCatalogSnapshot:
    metric_ids: set[UUID] = set()
    unit_ids: set[UUID] = set()

    def _add_ids(target: set[UUID], rows: Iterable[tuple[UUID | None, ...]]) -> None:
        for row in rows:
            for value in row:
                if value is not None:
                    target.add(value)

    _add_ids(
        metric_ids,
        db.query(MeasurementChannel.measurement_type_id)
        .filter(MeasurementChannel.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(MeasurementChannel.unit_id, MeasurementChannel.source_unit_id)
        .filter(MeasurementChannel.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(AssayResult.measurement_type_id)
        .join(Run, Run.id == AssayResult.run_id)
        .filter(Run.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(AssayResult.unit_id, AssayResult.canonical_unit_id)
        .join(Run, Run.id == AssayResult.run_id)
        .filter(Run.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(RunCalibration.metric_id)
        .filter(RunCalibration.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(
            RunVolumeSource.metric_id,
            RunVolumeSource.density_metric_id,
            RunVolumeSource.evaporation_metric_id,
        )
        .filter(RunVolumeSource.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(RunSolution.channel_metric_id)
        .filter(RunSolution.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(RunSolutionLine.unit_id)
        .join(RunSolution, RunSolution.id == RunSolutionLine.solution_id)
        .filter(RunSolution.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(RunSolutionAddition.unit_id)
        .join(RunSolution, RunSolution.id == RunSolutionAddition.solution_id)
        .filter(RunSolution.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(FactorDefinitionVersion.unit_id)
        .filter(FactorDefinitionVersion.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(ExperimentResponseSpecVersion.metric_id)
        .filter(ExperimentResponseSpecVersion.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        unit_ids,
        db.query(ExperimentResponseSpecVersion.output_unit_id)
        .filter(ExperimentResponseSpecVersion.workspace_id == workspace_id)
        .distinct(),
    )
    _add_ids(
        metric_ids,
        db.query(AnalysisResult.measurement_type_id)
        .join(AnalysisRun, AnalysisRun.id == AnalysisResult.analysis_run_id)
        .filter(AnalysisRun.workspace_id == workspace_id)
        .distinct(),
    )

    metrics = (
        db.query(MeasurementType)
        .filter(MeasurementType.id.in_(metric_ids))
        .order_by(MeasurementType.code, MeasurementType.id)
        .all()
        if metric_ids
        else []
    )
    for metric in metrics:
        if metric.default_unit_id is not None:
            unit_ids.add(metric.default_unit_id)

    loaded_units: dict[UUID, Unit] = {}
    pending = set(unit_ids)
    while pending:
        batch = db.query(Unit).filter(Unit.id.in_(pending)).all()
        pending = set()
        for unit in batch:
            loaded_units[unit.id] = unit
            if unit.base_unit_id is not None and unit.base_unit_id not in loaded_units:
                pending.add(unit.base_unit_id)

    sorted_units = sorted(loaded_units.values(), key=lambda u: (u.symbol, str(u.id)))
    return WorkspaceCatalogSnapshot(
        measurement_types=[
            CatalogMeasurementTypeRecord(
                id=m.id,
                code=m.code,
                name=m.name,
                description=m.description,
                default_unit_id=m.default_unit_id,
                data_type=m.data_type,
                method=m.method,
                basis=m.basis,
                wavelength=m.wavelength,
                assay_type=m.assay_type,
                is_timeseries=m.is_timeseries,
                measurement_category=m.measurement_category,
                analysis_role=m.analysis_role,
                quantity_kind=m.quantity_kind,
                species=m.species,
                reported_as=m.reported_as,
                current_version=m.current_version,
            )
            for m in metrics
        ],
        units=[
            CatalogUnitRecord(
                id=u.id,
                symbol=u.symbol,
                name=u.name,
                unit_type=u.unit_type,
                base_unit_id=u.base_unit_id,
                conversion_factor_exact=u.conversion_factor_exact,
                conversion_offset_exact=u.conversion_offset_exact,
            )
            for u in sorted_units
        ],
    )


def build_workspace_meta(db: Session, workspace: Workspace) -> WorkspaceMeta:
    """Build ``workspace.json`` with workspace metadata, vessels, and referenced catalog."""
    vessels = (
        db.query(Vessel)
        .filter(Vessel.workspace_id == workspace.id)
        .order_by(Vessel.created_at, Vessel.id)
        .all()
    )
    return WorkspaceMeta(
        workspace=WorkspaceInfo(
            id=workspace.id,
            slug=workspace.slug,
            name=workspace.name,
            status=workspace.status,
            dataset_citation=workspace.dataset_citation,
            created_at=workspace.created_at,
            updated_at=workspace.updated_at,
        ),
        vessels=[
            VesselRecord(
                id=v.id,
                name=v.name,
                total_volume_l=v.total_volume_l,
                tank_diameter_m=v.tank_diameter_m,
                impeller_type=v.impeller_type,
                impeller_count=v.impeller_count,
                impeller_diameter_m=v.impeller_diameter_m,
                power_number=v.power_number,
                power_number_origin=v.power_number_origin,
                power_number_reference=v.power_number_reference,
                baffle_count=v.baffle_count,
                sparger_type=v.sparger_type,
                max_airflow_l_min=v.max_airflow_l_min,
                max_agitation_rpm=v.max_agitation_rpm,
                max_head_pressure_kpa=v.max_head_pressure_kpa,
                record_revision=v.record_revision,
                created_at=v.created_at,
            )
            for v in vessels
        ],
        catalog=_collect_referenced_catalog(db, workspace.id),
    )
