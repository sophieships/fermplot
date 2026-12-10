"""The run detail record that the run detail route and the export bundle both serve."""

from sqlalchemy.orm import Session

from app.core.release import running_release
from app.models.domain import Run
from app.models.run_gas import RunGasSource
from app.schemas.auth import Principal
from app.schemas.runs import OrganismRef, RunDetail
from app.services.run_scale_descriptors import read_scale_descriptors
from app.services.run_status_moves import has_curated_generation
from app.services.scientific_catalog import run_data_catalog_fingerprint


def run_detail_read(
    db: Session, actor: Principal, run: Run, *, catalog_fingerprint: str | None = None
) -> RunDetail:
    """Project one run's detail record, the shape the API and the export bundle both serve."""
    workspace = actor.active_workspace
    gas_source = db.get(RunGasSource, run.id)
    return RunDetail(
        catalog_fingerprint=catalog_fingerprint or run_data_catalog_fingerprint(db),
        server_release=running_release(),
        id=str(run.id),
        name=run.name,
        dataset_citation=workspace.dataset_citation if workspace else None,
        description=run.description,
        status=run.status,
        has_curated_generation=has_curated_generation(db, run.id),
        has_gas_source=gas_source is not None,
        data_revision=run.data_revision,
        vessel_id=run.vessel_id,
        scale_descriptors=read_scale_descriptors(db, actor, run, gas_source=gas_source),
        timezone=run.timezone,
        origin_ts_utc=run.origin_ts_utc,
        origin_kind=run.origin_kind,
        run_start_ts_utc=run.run_start_ts_utc,
        run_end_ts_utc=run.run_end_ts_utc,
        duration_hours=run.duration_hours,
        organism=None if run.organism is None else OrganismRef.model_validate(run.organism),
        strain=run.strain,
        operation_mode=run.operation_mode,
        operation_mode_origin=run.operation_mode_origin,
        metadata=run.run_metadata,
        experiment_id=str(run.experiment_id) if run.experiment_id else None,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )
