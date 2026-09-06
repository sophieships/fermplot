"""Bounded current and immutable historical study design downloads."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.commands import COMMAND_CACHE_CONTROL
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.schemas.auth import Principal
from app.schemas.experiment_export import ExperimentExportManifest
from app.services.experiment_export import design_csv, export_experiment

router = APIRouter()


@router.get(
    "/experiments/{experiment_id}/export",
    response_model=ExperimentExportManifest,
    operation_id="export_experiment_design",
    dependencies=[Depends(require_workspace_viewer)],
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
@limiter.limit(DATA_LIMIT)
def get_export(
    request: Request,
    experiment_id: UUID,
    format: Literal["json", "csv"] = Query("json"),
    unit_ids: list[UUID] | None = Query(None, min_length=1, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    include_retired: bool = Query(False),
    completion_snapshot_id: UUID | None = Query(None),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Download an explicitly described selection without implying a full-cohort export."""
    manifest = export_experiment(
        db,
        active_workspace(actor).id,
        experiment_id,
        unit_ids=unit_ids,
        limit=limit,
        offset=offset,
        include_retired=include_retired,
        completion_snapshot_id=completion_snapshot_id,
    )
    if format == "csv":
        content, media_type = design_csv(manifest), "text/csv; charset=utf-8"
    else:
        content = json.dumps(manifest.model_dump(mode="json"), sort_keys=True).encode()
        media_type = "application/json"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Cache-Control": COMMAND_CACHE_CONTROL,
            "Content-Disposition": f'attachment; filename="experiment-{experiment_id}.{format}"',
            "X-Experiment-Record-Revision": manifest.source.record_revision,
            "X-Experiment-Context-Revision": manifest.source.context_revision,
        },
    )
