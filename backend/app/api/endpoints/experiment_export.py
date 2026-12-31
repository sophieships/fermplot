"""Bounded current and immutable historical study design downloads."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.admission import demo_preparation
from app.api.command_routes import private_refusals
from app.api.excel_download import excel_download
from app.api.refusals import MATRIX_SORT_REFUSALS, TEXT, coded_refusal, validation_responses
from app.auth import active_workspace, require_workspace_viewer
from app.core.access_log import route_template
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import TargetType
from app.schemas.auth import Principal
from app.schemas.experiment_export import ExperimentExportManifest, ExperimentMatrixExport
from app.schemas.prepared_study import PreparedSelection, matrix_query_controls
from app.services.excel import XLSX
from app.services.experiment_export import (
    design_csv,
    export_experiment,
    export_response_matrix,
    matrix_csv,
)
from app.services.export_audit import record_export_audit

router = APIRouter()


def _export_audit_parameters(
    *,
    format: Literal["json", "csv", "xlsx"],
    representation: Literal["design", "matrix"],
    unit_ids: list[UUID] | None,
    run_ids: list[UUID] | None,
    reference_run_ids: list[UUID] | None,
    response_ids: list[UUID] | None,
    sort_response_id: UUID | None,
    direction: Literal["asc", "desc"],
    limit: int,
    offset: int,
    include_retired: bool,
    completion_snapshot_id: UUID | None,
    factor_version_ids: str | None,
    condition_kind: Literal["planned", "recorded"] | None,
    sort: str | None,
    group_by: Literal["treatment"] | None,
    value_filter: str | None,
) -> dict[str, object]:
    parameters: dict[str, object] = {
        "format": format,
        "representation": representation,
        "limit": limit,
        "offset": offset,
        "include_retired": include_retired,
        "direction": direction,
    }
    if completion_snapshot_id is not None:
        parameters["completion_snapshot_id"] = str(completion_snapshot_id)
    if unit_ids is not None:
        parameters["unit_ids"] = [str(uid) for uid in unit_ids]
    if run_ids is not None:
        parameters["run_ids"] = [str(rid) for rid in run_ids]
    if reference_run_ids is not None:
        parameters["reference_run_ids"] = [str(rid) for rid in reference_run_ids]
    if response_ids is not None:
        parameters["response_ids"] = [str(rid) for rid in response_ids]
    if sort_response_id is not None:
        parameters["sort_response_id"] = str(sort_response_id)
    if factor_version_ids is not None:
        parameters["factor_version_ids"] = factor_version_ids
    if condition_kind is not None:
        parameters["condition_kind"] = condition_kind
    if sort is not None:
        parameters["sort"] = sort
    if group_by is not None:
        parameters["group_by"] = group_by
    if value_filter is not None:
        parameters["value_filter"] = value_filter
    return parameters


@router.get(
    "/experiments/{experiment_id}/export",
    response_model=ExperimentExportManifest | ExperimentMatrixExport,
    operation_id="export_experiment_design",
    dependencies=[Depends(require_workspace_viewer), Depends(demo_preparation)],
    responses={
        200: {
            "content": {
                XLSX: {"schema": {"type": "string", "format": "binary"}},
                "text/csv": {"schema": {"type": "string"}},
            }
        },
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
    format: Literal["json", "csv", "xlsx"] = Query("json"),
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
    db: Session = Depends(get_db),
) -> Response:
    """Download an explicitly described selection without implying a full-cohort export."""
    workspace_id = active_workspace(actor).id
    with private_refusals():
        if format == "xlsx" and (representation != "matrix" or completion_snapshot_id is not None):
            raise Refusal(
                RefusalKind.INVALID,
                "invalid_export_selection",
                message="Download Excel from the current results matrix.",
            )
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
            if format == "xlsx":
                return excel_download(request, db, actor, (experiment_id, selection))
            bind = db.get_bind()
            db.close()
            with scientific_read_session(bind, operation=route_template(request.scope)) as snapshot:
                manifest = export_response_matrix(
                    snapshot,
                    workspace_id,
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
            bind = db.get_bind()
            db.close()
            with scientific_read_session(bind, operation=route_template(request.scope)) as snapshot:
                manifest = export_experiment(
                    snapshot,
                    workspace_id,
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
        record_export_audit(
            bind,
            request=request,
            actor=actor,
            target_type=TargetType.EXPERIMENT,
            target_id=str(experiment_id),
            workspace_id=workspace_id,
            parameters=_export_audit_parameters(
                format=format,
                representation=representation,
                unit_ids=unit_ids,
                run_ids=run_ids,
                reference_run_ids=reference_run_ids,
                response_ids=response_ids,
                sort_response_id=sort_response_id,
                direction=direction,
                limit=limit,
                offset=offset,
                include_retired=include_retired,
                completion_snapshot_id=completion_snapshot_id,
                factor_version_ids=factor_version_ids,
                condition_kind=condition_kind,
                sort=sort,
                group_by=group_by,
                value_filter=value_filter,
            ),
        )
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
