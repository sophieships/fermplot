"""Release the scientific snapshot before formatting the workbook or delivering bytes."""

import sqlite3
from contextlib import closing
from uuid import UUID

from fastapi import Request
from sqlalchemy.orm import Session

from app.api.bundle_response import PreparedBundleResponse, register_prepared_bundle
from app.auth import active_workspace
from app.core.access_log import route_template
from app.core.release import running_release
from app.db.database import scientific_read_session
from app.kernel.wire import NO_STORE
from app.models.domain import TargetType
from app.schemas.auth import Principal
from app.schemas.meeting_sheet import MeetingSheet
from app.schemas.prepared_study import PreparedSelection
from app.schemas.runs import RunComparisonRequest
from app.schemas.vessels import ScaleMetric
from app.services.excel import XLSX, ExcelData
from app.services.excel_selection import collect_excel
from app.services.export_audit import record_export_audit
from app.services.prepared_study import read_study_matrix


def excel_download(
    request: Request,
    db: Session,
    actor: Principal,
    selection: list[UUID] | RunComparisonRequest | tuple[UUID, PreparedSelection],
    *,
    meeting: MeetingSheet | None = None,
    omit_scale: list[ScaleMetric] | None = None,
) -> PreparedBundleResponse:
    workspace = active_workspace(actor).id
    bind = db.get_bind()
    db.close()
    target, identity = TargetType.WORKSPACE, workspace
    name = "comparison" if isinstance(selection, RunComparisonRequest) else "runs"
    with closing(sqlite3.connect("")) as spool:
        data = ExcelData(spool, running_release() or request.app.version)
        with scientific_read_session(
            bind, operation=route_template(request.scope), timeout_ms=30_000
        ) as snapshot:
            if isinstance(selection, tuple):
                target, identity = TargetType.EXPERIMENT, selection[0]
                name = f"experiment-{identity}"
                matrix = read_study_matrix(snapshot, workspace, *selection)
                ids = collect_excel(data, snapshot, actor, matrix)
            else:
                ids = collect_excel(data, snapshot, actor, selection, omit_scale=omit_scale)
                if isinstance(selection, list) and len(ids) == 1:
                    target, identity = TargetType.RUN, selection[0]
                    name = f"run-{identity}"
        if meeting:
            data.meeting = meeting
            data.about.append(
                (
                    "Meeting table",
                    "Values from Compare at download. Other sheets use the server snapshot.",
                )
            )
        path = data.save()
    try:
        register_prepared_bundle(request, path)
        filename = f"fermplot-{name}.xlsx"
        record_export_audit(
            bind,
            request=request,
            actor=actor,
            target_type=target,
            target_id=str(identity),
            workspace_id=workspace,
            parameters={
                "format": "xlsx",
                "filename": filename,
                "run_ids": ids,
                **({"omit_scale": omit_scale} if omit_scale is not None else {}),
            },
        )
        headers = dict(NO_STORE)
        if data.notice is not None:
            headers["X-Export-Notice"] = data.notice
        return PreparedBundleResponse(path, media_type=XLSX, filename=filename, headers=headers)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
