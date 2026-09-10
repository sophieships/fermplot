"""Bounded current and immutable historical study design downloads."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.commands import COMMAND_CACHE_CONTROL
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.schemas.auth import Principal
from app.schemas.experiment_export import ExperimentExportManifest, ExperimentMatrixExport
from app.schemas.prepared_study import PreparedSelection
from app.services.experiment_export import (
    design_csv, export_experiment, export_response_matrix, matrix_csv,
)

router = APIRouter()


@router.get(
    "/experiments/{experiment_id}/export",
    response_model=ExperimentExportManifest | ExperimentMatrixExport,
    operation_id="export_experiment_design",
    dependencies=[Depends(require_workspace_viewer)],
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
@limiter.limit(DATA_LIMIT)
def get_export(
    request: Request,
    experiment_id: UUID,
    format: Literal["json", "csv"] = Query("json"),
    representation: Literal["design", "matrix"] = Query("design"),
    unit_ids: list[UUID] | None = Query(None, min_length=1, max_length=200),
    run_ids: list[UUID] | None = Query(None, min_length=1, max_length=512),
    reference_run_ids: list[UUID] | None = Query(None, max_length=12),
    response_ids: list[UUID] | None = Query(None, min_length=1, max_length=12),
    sort_response_id: UUID | None = Query(None),
    direction: Literal["asc", "desc"] = Query("asc"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    include_retired: bool = Query(False),
    completion_snapshot_id: UUID | None = Query(None),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
):
    """Download an explicitly described selection without implying a full-cohort export."""
    try:
        if representation == "matrix":
            if unit_ids is not None or include_retired:
                raise HTTPException(422, detail={"code": "invalid_export_selection"})
            try:
                selection = PreparedSelection(
                    run_ids=run_ids, reference_run_ids=reference_run_ids or [],
                    response_ids=response_ids, limit=limit, offset=offset,
                    sort_response_id=sort_response_id, direction=direction,
                )
            except ValidationError as exc:
                raise HTTPException(422, detail={"code": "invalid_export_selection"}) from exc
            manifest = export_response_matrix(
                db, active_workspace(actor).id, experiment_id, selection, completion_snapshot_id,
            )
            serialize_csv = matrix_csv
        else:
            if (run_ids is not None or reference_run_ids is not None or response_ids is not None
                    or sort_response_id is not None or direction != "asc"):
                raise HTTPException(422, detail={"code": "invalid_export_selection"})
            manifest = export_experiment(
                db, active_workspace(actor).id, experiment_id,
                unit_ids=unit_ids, limit=limit, offset=offset, include_retired=include_retired,
                completion_snapshot_id=completion_snapshot_id,
            )
            serialize_csv = design_csv
        if format == "csv":
            content, media_type = serialize_csv(manifest), "text/csv; charset=utf-8"
        else:
            content = json.dumps(manifest.model_dump(mode="json"), sort_keys=True).encode()
            media_type = "application/json"
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), "Cache-Control": COMMAND_CACHE_CONTROL}
        if exc.status_code == 404:
            exc.detail = {"code": "not_found"}
        raise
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
