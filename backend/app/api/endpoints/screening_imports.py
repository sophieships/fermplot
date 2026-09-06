"""Screening plate import: preview a reviewed file, admit one publication, read its result."""

import hashlib
import logging
import shutil
import tempfile
import uuid
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.api.endpoints.experiments import run_scoped_command
from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.capabilities import require_capability_enabled
from app.core.commands import COMMAND_CACHE_CONTROL, require_idempotency_key, versioned_etag
from app.core.rate_limit import DATA_LIMIT, UPLOAD_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    ScreeningImportBatch,
    ScreeningImportMode,
    ScreeningImportState,
    ScreeningPlateFormat,
    UploadedFile as UploadedFileRow,
)
from app.schemas.auth import Principal
from app.schemas.screening_imports import (
    PlateCellRead,
    ScreeningBatchRead,
    ScreeningCommitRequest,
    ScreeningMappingInput,
    ScreeningPreviewRead,
    ScreeningProblemRead,
    ScreeningResultRead,
)
from app.services.command_receipts import CommandRequest
from app.services.experiments import visible_experiment
from app.services.screening_csv import (
    MAX_FILE_BYTES,
    ScreeningColumnMapping,
    ScreeningMapping,
    ScreeningMappingError,
)
from app.services.screening_imports import (
    ScreeningImportError,
    ScreeningPreview,
    admit_commit,
    batch_etag,
    create_preview,
    visible_batch,
)
from app.services.upload_storage import build_durable_upload_path

logger = logging.getLogger(__name__)
router = APIRouter()

SCREENING_STORAGE_PREFIX = "screening-imports"
_MAPPING = TypeAdapter(ScreeningMappingInput)


def _screening_enabled() -> None:
    require_capability_enabled("screening")


def _parse_mapping(mapping: str = Form(...)) -> ScreeningMapping:
    if len(mapping.encode("utf-8")) > 64 * 1024:
        raise HTTPException(413, detail={"code": "screening_mapping_too_large"})
    try:
        parsed = _MAPPING.validate_json(mapping)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_screening_mapping"}) from exc
    try:
        return ScreeningMapping(
            mode=ScreeningImportMode(parsed.mode),
            plate_format=ScreeningPlateFormat(parsed.plate_format),
            timezone=parsed.timezone,
            method=parsed.method,
            quality=parsed.quality,
            columns=tuple(
                ScreeningColumnMapping(
                    column=column.column.strip().casefold(),
                    measurement_type_id=column.measurement_type_id,
                    unit_id=column.unit_id,
                )
                for column in parsed.columns
            ),
        )
    except ScreeningMappingError as exc:
        raise HTTPException(
            422, detail={"code": "invalid_screening_mapping", "message": str(exc)}
        ) from exc


def _read_bounded(upload: UploadFile) -> bytes:
    payload = upload.file.read(MAX_FILE_BYTES + 1)
    if len(payload) > MAX_FILE_BYTES:
        raise HTTPException(
            413, detail={"code": "screening_file_too_large", "limit_bytes": MAX_FILE_BYTES}
        )
    if not payload:
        raise HTTPException(422, detail={"code": "screening_file_empty"})
    return payload


def _require_human_session(actor: Principal) -> None:
    """Refuse a service identity: a screening import is reviewed by a person, per import."""
    if actor.principal_type != "user" or actor.credential_type == "api_key":
        raise HTTPException(403, detail={"code": "screening_human_session_required"})


def _experiment_visibility(
    experiment_id: uuid.UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    visible_experiment(db, active_workspace(actor).id, experiment_id)


def _batch_visibility(
    batch_id: uuid.UUID,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    visible_batch(db, active_workspace(actor).id, batch_id)


@router.post(
    "/experiments/{experiment_id}/imports/preview",
    response_model=ScreeningPreviewRead,
    operation_id="preview_screening_import",
    dependencies=[
        Depends(_screening_enabled),
        Depends(_experiment_visibility),
        Depends(require_workspace_technician),
    ],
)
@limiter.limit(UPLOAD_LIMIT)
def post_preview(
    request: Request,
    experiment_id: uuid.UUID,
    file: UploadFile = File(...),
    mapping: ScreeningMapping = Depends(_parse_mapping),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> ScreeningPreviewRead:
    """Retain the file once, report everything blocking a commit, and write no science."""
    _require_human_session(actor)
    workspace_id = active_workspace(actor).id
    payload = _read_bounded(file)
    safe_name = Path(file.filename or "screening.csv").name
    if not safe_name or safe_name != (file.filename or "screening.csv"):
        raise HTTPException(422, detail={"code": "screening_filename_invalid"})
    retained_path: Path | None = None

    def retain() -> uuid.UUID:
        nonlocal retained_path
        uploaded = UploadedFileRow(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            filename=safe_name,
            file_size=len(payload),
            status="completed",
            upload_metadata={
                "file_kind": "screening",
                "sha256": hashlib.sha256(payload).hexdigest(),
            },
        )
        db.add(uploaded)
        db.flush()
        relative = f"{SCREENING_STORAGE_PREFIX}/{uploaded.id}"
        retained_path = build_durable_upload_path(relative, safe_name)
        with tempfile.NamedTemporaryFile(
            dir=retained_path.parent, prefix=f"{uploaded.id}_", suffix=".tmp", delete=False
        ) as buffer:
            buffer.write(payload)
            staged = Path(buffer.name)
        shutil.move(str(staged), str(retained_path))
        uploaded.file_path = f"{relative}/{safe_name}"
        return uploaded.id

    try:
        preview = create_preview(
            db,
            actor=actor,
            workspace_id=workspace_id,
            experiment_id=experiment_id,
            payload=payload,
            mapping=mapping,
            retain=retain,
        )
        db.commit()
    except Exception:
        db.rollback()
        if retained_path is not None:
            retained_path.unlink(missing_ok=True)
        raise
    return _preview_read(experiment_id, preview, mapping)


def _preview_read(
    experiment_id: uuid.UUID, preview: ScreeningPreview, mapping: ScreeningMapping
) -> ScreeningPreviewRead:
    batch = preview.batch
    return ScreeningPreviewRead(
        batch_id=None if batch is None else batch.id,
        experiment_id=experiment_id,
        mode=mapping.mode.value,
        plate_format=mapping.plate_format.value,
        parser_version=preview.manifest.parser_version,
        state=None if batch is None else batch.state,
        file_sha256=preview.manifest.file_sha256,
        byte_length=preview.manifest.byte_length,
        mapping_digest=mapping.digest,
        manifest_digest=preview.manifest.digest,
        row_count=len(preview.manifest.rows),
        mapped_metric_count=len(mapping.columns),
        problem_total=preview.problem_total,
        problems=[ScreeningProblemRead(**problem.as_dict()) for problem in preview.problems],
        plate=[PlateCellRead(**cell.as_dict()) for cell in preview.plate],
        expected_record_revision=str(preview.record_revision),
        expected_context_revision=str(preview.context_revision),
        expires_at=None if batch is None else batch.expires_at,
        etag=None if batch is None else batch_etag(batch),
    )


@router.post(
    "/imports/{batch_id}/commit",
    response_model=ScreeningBatchRead,
    operation_id="commit_screening_import",
    status_code=202,
    dependencies=[
        Depends(_screening_enabled),
        Depends(_batch_visibility),
        Depends(require_workspace_technician),
    ],
)
@limiter.limit(DATA_LIMIT)
def post_commit(
    request: Request,
    response: Response,
    batch_id: uuid.UUID,
    body: ScreeningCommitRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> ScreeningBatchRead:
    """Admit one all-or-nothing publication of an unexpired, problem-free preview."""
    _require_human_session(actor)
    workspace_id = active_workspace(actor).id
    batch = visible_batch(db, workspace_id, batch_id)
    values = body.model_dump(mode="json")
    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="screening.imports.commit",
            idempotency_key=key,
            path={"batch_id": str(batch_id)},
            body=values,
            precondition=versioned_etag(
                "experiment", batch.experiment_id, int(values["expected_record_revision"])
            ),
        ),
        handler=lambda context: admit_commit(db, context, batch_id),
        check_visibility=lambda: visible_batch(db, workspace_id, batch_id),
        minimum_role="technician",
        capability="screening",
    )
    committed = visible_batch(db, workspace_id, batch_id)
    response.status_code = outcome.receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["Command-Receipt-ID"] = str(outcome.receipt.id)
    response.headers["ETag"] = batch_etag(committed)
    return _batch_read(committed)


def _batch_read(batch: ScreeningImportBatch) -> ScreeningBatchRead:
    return ScreeningBatchRead(
        id=batch.id,
        experiment_id=batch.experiment_id,
        mode=batch.mode,
        plate_format=batch.plate_format,
        parser_version=batch.parser_version,
        state=batch.state,
        file_sha256=batch.file_sha256,
        byte_length=batch.byte_length,
        mapping_digest=batch.mapping_digest,
        manifest_digest=batch.manifest_digest,
        result_digest=batch.result_digest,
        row_count=batch.row_count,
        mapped_metric_count=batch.mapped_metric_count,
        problem_count=batch.problem_count,
        failure_code=batch.failure_code,
        failure_detail=batch.failure_detail,
        control_revision=str(batch.control_revision),
        etag=batch_etag(batch),
        expires_at=batch.expires_at,
        created_at=batch.created_at,
        committed_at=batch.committed_at,
        published_at=batch.published_at,
    )


@router.get(
    "/imports/{batch_id}",
    response_model=ScreeningBatchRead,
    operation_id="get_screening_import",
    dependencies=[Depends(_screening_enabled), Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_batch(
    request: Request,
    response: Response,
    batch_id: uuid.UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ScreeningBatchRead:
    """Report one batch's durable state and the digest of any result it published."""
    batch = visible_batch(db, active_workspace(actor).id, batch_id)
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["ETag"] = batch_etag(batch)
    return _batch_read(batch)


@router.get(
    "/imports/{batch_id}/result",
    response_model=ScreeningResultRead,
    operation_id="get_screening_import_result",
    dependencies=[Depends(_screening_enabled), Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_result(
    request: Request,
    batch_id: uuid.UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ScreeningResultRead:
    """Return the immutable manifest a published batch produced, permanently."""
    batch = visible_batch(db, active_workspace(actor).id, batch_id)
    if batch.state != ScreeningImportState.PUBLISHED:
        raise ScreeningImportError(409, "screening_import_unpublished", state=batch.state)
    return ScreeningResultRead(
        batch_id=batch.id,
        result_digest=batch.result_digest,
        published_at=batch.published_at,
        manifest=batch.result_manifest,
    )
