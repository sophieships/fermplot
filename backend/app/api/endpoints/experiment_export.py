"""Bounded current and immutable historical study design downloads."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation
from app.api.command_routes import private_refusals
from app.api.refusals import MATRIX_SORT_REFUSALS, TEXT, coded_refusal, validation_responses
from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_scientific_db
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.schemas.auth import Principal
from app.schemas.experiment_export import ExperimentExportManifest, ExperimentMatrixExport
from app.schemas.prepared_study import PreparedSelection, matrix_query_controls
from app.services.experiment_export import (
    design_csv,
    export_experiment,
    export_response_matrix,
    matrix_csv,
)

router = APIRouter()


@router.get(
    "/experiments/{experiment_id}/export",
    response_model=ExperimentExportManifest | ExperimentMatrixExport,
    operation_id="export_experiment_design",
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
    responses={
        200: {"content": {"text/csv": {"schema": {"type": "string"}}}},
        **validation_responses(
            coded_refusal("invalid_export_selection", message=TEXT),
            *MATRIX_SORT_REFUSALS,
        ),
    },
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
    offset: Offset = 0,
    include_retired: bool = Query(False),
    completion_snapshot_id: UUID | None = Query(None),
    factor_version_ids: str | None = Query(None, max_length=65536),
    condition_kind: Literal["planned", "recorded"] | None = Query(None),
    sort: str | None = Query(None, max_length=512),
    group_by: Literal["treatment"] | None = Query(None),
    value_filter: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db),
) -> Response:
    """Download an explicitly described selection without implying a full-cohort export."""
    with private_refusals():
        if representation == "matrix":
            if unit_ids is not None or include_retired:
                raise Refusal(
                    RefusalKind.INVALID,
                    "invalid_export_selection",
                    message="The selection is invalid for this export representation.",
                )
            try:
                selection = PreparedSelection(
                    run_ids=run_ids,
                    reference_run_ids=reference_run_ids or [],
                    response_ids=response_ids,
                    limit=limit,
                    offset=offset,
                    sort_response_id=sort_response_id,
                    direction=direction,
                    **matrix_query_controls(
                        factor_version_ids=factor_version_ids,
                        condition_kind=condition_kind,
                        sort=sort,
                        group_by=group_by,
                        value_filter=value_filter,
                    ),
                )
            except ValidationError as exc:
                raise Refusal(
                    RefusalKind.INVALID,
                    "invalid_export_selection",
                    message="The selection is invalid for this export representation.",
                ) from exc
            manifest = export_response_matrix(
                db,
                active_workspace(actor).id,
                experiment_id,
                selection,
                completion_snapshot_id,
            )
            content = matrix_csv(manifest) if format == "csv" else None
        else:
            if (
                run_ids is not None
                or reference_run_ids is not None
                or response_ids is not None
                or sort_response_id is not None
                or direction != "asc"
                or factor_version_ids is not None
                or condition_kind is not None
                or sort is not None
                or group_by is not None
                or value_filter is not None
            ):
                raise Refusal(
                    RefusalKind.INVALID,
                    "invalid_export_selection",
                    message="The selection is invalid for this export representation.",
                )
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
            content = design_csv(manifest) if format == "csv" else None
        if content is None:
            content = json.dumps(manifest.model_dump(mode="json"), sort_keys=True).encode()
        media_type = "text/csv; charset=utf-8" if format == "csv" else "application/json"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            **NO_STORE,
            "Content-Disposition": f'attachment; filename="experiment-{experiment_id}.{format}"',
            "X-Experiment-Record-Revision": manifest.source.record_revision,
            "X-Experiment-Context-Revision": manifest.source.context_revision,
        },
    )
