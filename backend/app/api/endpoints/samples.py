"""Read and single-record write endpoints for run samples and offline assays."""

from collections.abc import Generator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.engine import Row
from sqlalchemy.orm import Query as OrmQuery
from sqlalchemy.orm import Session

from app.api.command_routes import run_command
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import (
    require_workspace_scientist,
    require_workspace_technician,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.commands import require_idempotency_key
from app.core.listing import Offset
from app.core.quality import requested_quality_filter
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AssayResult, MeasurementType, Run, Sample, Unit
from app.schemas.auth import Principal
from app.schemas.runs import RunCommandReceiptRead
from app.schemas.samples import (
    AssayResultCorrectRequest,
    AssayResultCreateRequest,
    AssayResultListResponse,
    CorrectionHistoryRead,
    SampleCorrectRequest,
    SampleCreateRequest,
    SampleListResponse,
    SampleRead,
)
from app.services.assay_reads import assay_result_query, assay_result_read, sample_read
from app.services.command_receipts import command_body
from app.services.run_commands import visible_run
from app.services.run_frame_hours import ELAPSED_HOURS_DISAGREE
from app.services.sample_commands import (
    ASSAY_RESULT_EXISTS,
    correct_assay_result,
    correct_sample,
    visible_sample,
)
from app.services.sample_commands import (
    create_assay_result as create_assay_result_command,
)
from app.services.sample_commands import (
    create_sample as create_sample_command,
)
from app.services.unit_resolution import (
    ASSAY_UNIT_INCOMPATIBLE_CODE,
    AssayUnitIncompatibleError,
    RejectedCanonicalUnitError,
)

router = APIRouter(dependencies=[Depends(require_auth)])
_NUMBER: dict[str, object] = {"type": "number"}
_KIND_PRECONDITIONS = {
    **refusal_responses(
        428,
        "A withdrawal kind declaration requires If-Match",
        coded_refusal("precondition_required"),
    ),
    **refusal_responses(
        412,
        "If-Match names an earlier run data revision",
        coded_refusal("precondition_failed", current_record_revision=TEXT, etag=TEXT),
    ),
}
HOURS_DISAGREE = coded_refusal(
    ELAPSED_HOURS_DISAGREE,
    message=TEXT,
    field=TEXT,
    supplied_hours=_NUMBER,
    derived_hours=_NUMBER,
)


def _after_id_without_cursor() -> Refusal:
    return Refusal(
        RefusalKind.INVALID,
        "after_id_requires_cursor",
        message="after_id requires cursor pagination",
    )


def _get_scoped_run_or_404(
    db: Session,
    run_id: UUID,
    principal: Principal,
) -> Run:
    run = (
        scope_workspace_query(db.query(Run), Run.workspace_id, principal)
        .filter(Run.id == run_id)
        .first()
    )
    if run is None:
        raise workspace_not_found()
    return run


def _get_scoped_observation[Observation: (Sample, AssayResult)](
    db: Session,
    model: type[Observation],
    observation_id: UUID,
    principal: Principal,
) -> Observation:
    observation = (
        scope_workspace_query(
            db.query(model).join(Run, model.run_id == Run.id), Run.workspace_id, principal
        )
        .filter(model.id == observation_id)
        .first()
    )
    if observation is None:
        raise workspace_not_found()
    return observation


def _assay_results_response(
    query: OrmQuery[Row[tuple[AssayResult, MeasurementType, Unit | None, Unit | None]]],
    *,
    limit: int,
    offset: int,
) -> AssayResultListResponse:
    total = query.count()
    rows = query.offset(offset).limit(limit).all()
    return AssayResultListResponse(
        assay_results=[assay_result_read(*row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(rows) < total,
    )


@router.get(
    "/runs/{run_id}/samples",
    response_model=SampleListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_samples(
    request: Request,
    run_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: Offset = 0,
    cursor: bool = Query(False),
    after_id: UUID | None = Query(None),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> SampleListResponse:
    """List samples collected for a run."""
    _get_scoped_run_or_404(db, run_id, principal)
    query = db.query(Sample).filter(Sample.run_id == run_id)
    total = query.count()
    if after_id is not None and not cursor:
        raise _after_id_without_cursor()
    if cursor:
        cursor_query = query
        if after_id is not None:
            cursor_query = cursor_query.filter(Sample.id > after_id)
        page = cursor_query.order_by(Sample.id).limit(limit + 1).all()
        has_more = len(page) > limit
        samples = page[:limit]
        return SampleListResponse(
            samples=[sample_read(sample) for sample in samples],
            total=total,
            limit=limit,
            offset=0,
            has_more=has_more,
            next_cursor=samples[-1].id if has_more and samples else None,
        )

    samples = (
        query.order_by(
            Sample.sample_time_hours.is_(None),
            Sample.sample_time_hours,
            Sample.sample_code,
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    return SampleListResponse(
        samples=[sample_read(sample) for sample in samples],
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(samples) < total,
    )


@router.post(
    "/runs/{run_id}/samples",
    response_model=RunCommandReceiptRead,
    status_code=201,
    responses={**_KIND_PRECONDITIONS, **validation_responses(HOURS_DISAGREE)},
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_run_sample(
    request: Request,
    response: Response,
    run_id: UUID,
    payload: SampleCreateRequest,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Create one sample for a run and answer the command's receipt."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="sample.create",
        target=("run_id", run_id),
        minimum_role="technician",
        visible=visible_run,
        body=command_body(payload),
        precondition=if_match,
        handler=lambda context, scoped_id: create_sample_command(db, context, scoped_id, payload),
    )


@router.get(
    "/samples/{sample_id}",
    response_model=SampleRead,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_sample(
    request: Request,
    sample_id: UUID,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> SampleRead:
    """Return one sample by id."""
    return sample_read(_get_scoped_observation(db, Sample, sample_id, principal))


@router.get(
    "/runs/{run_id}/assay-results",
    response_model=AssayResultListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_run_assay_results(
    request: Request,
    run_id: UUID,
    result_id: UUID | None = Query(None),
    sample_id: UUID | None = Query(None),
    metric_code: str | None = Query(None),
    quality: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: Offset = 0,
    cursor: bool = Query(False),
    after_id: UUID | None = Query(None),
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AssayResultListResponse:
    """List assay results for a run, optionally filtered by result, sample, metric, or quality."""
    _get_scoped_run_or_404(db, run_id, principal)
    allowed_qualities = requested_quality_filter(quality)

    query = assay_result_query(db).filter(AssayResult.run_id == run_id)
    if result_id is not None:
        query = query.filter(AssayResult.id == result_id)
    if sample_id is not None:
        query = query.filter(AssayResult.sample_id == sample_id)
    if metric_code not in (None, ""):
        query = query.filter(MeasurementType.code == metric_code)
    if allowed_qualities is not None:
        query = query.filter(AssayResult.quality.in_(allowed_qualities))

    if after_id is not None and not cursor:
        raise _after_id_without_cursor()
    if cursor:
        total = query.count()
        if after_id is not None:
            query = query.filter(AssayResult.id > after_id)
        page = query.order_by(AssayResult.id).limit(limit + 1).all()
        has_more = len(page) > limit
        rows = page[:limit]
        return AssayResultListResponse(
            assay_results=[assay_result_read(*row) for row in rows],
            total=total,
            limit=limit,
            offset=0,
            has_more=has_more,
            next_cursor=rows[-1][0].id if has_more and rows else None,
        )

    return _assay_results_response(
        query.order_by(AssayResult.created_at, AssayResult.id),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/samples/{sample_id}/assay-results",
    response_model=AssayResultListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_sample_assay_results(
    request: Request,
    sample_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: Offset = 0,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> AssayResultListResponse:
    """List assay results for a single sample."""
    _get_scoped_observation(db, Sample, sample_id, principal)
    query = (
        assay_result_query(db)
        .filter(AssayResult.sample_id == sample_id)
        .order_by(AssayResult.created_at, AssayResult.id)
    )
    return _assay_results_response(query, limit=limit, offset=offset)


_ASSAY_UNIT_REFUSALS = validation_responses(
    coded_refusal(
        "unknown_unit", message=TEXT, unit=TEXT, accepted_units={"type": "array", "items": TEXT}
    ),
    coded_refusal(
        ASSAY_UNIT_INCOMPATIBLE_CODE,
        message=TEXT,
        analyte=TEXT,
        unit=TEXT,
        canonical_unit={"type": ["string", "null"]},
    ),
)


@router.post(
    "/samples/{sample_id}/assay-results",
    response_model=RunCommandReceiptRead,
    status_code=201,
    responses={
        **_ASSAY_UNIT_REFUSALS,
        **refusal_responses(
            409,
            "A manual result already exists for the sample, analyte, and method",
            coded_refusal(
                ASSAY_RESULT_EXISTS, message=TEXT, existing_result_id={**TEXT, "format": "uuid"}
            ),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(WRITE_LIMIT)
def create_assay_result(
    request: Request,
    response: Response,
    sample_id: UUID,
    payload: AssayResultCreateRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Create one offline assay result for a sample and answer the command's receipt."""
    with _assay_unit_refusals():
        return run_command(
            request,
            response,
            db,
            actor,
            key,
            operation="assay_result.create",
            target=("sample_id", sample_id),
            minimum_role="technician",
            visible=visible_sample,
            body=command_body(payload),
            handler=lambda context, scoped_id: create_assay_result_command(
                db, context, scoped_id, payload
            ),
        )


@contextmanager
def _assay_unit_refusals() -> Generator[None]:
    try:
        yield
    except RejectedCanonicalUnitError as exc:
        raise Refusal(
            RefusalKind.INVALID,
            "unknown_unit",
            message=str(exc),
            unit=exc.symbol,
            accepted_units=[],
        ) from exc
    except AssayUnitIncompatibleError as exc:
        raise Refusal(
            RefusalKind.INVALID, exc.code, message=str(exc), detail_fields=exc.context
        ) from exc


@router.post(
    "/samples/{sample_id}/corrections",
    response_model=RunCommandReceiptRead,
    responses={
        **_KIND_PRECONDITIONS,
        **validation_responses(
            HOURS_DISAGREE,
            coded_refusal("sample_time_out_of_range", message=TEXT, field=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def record_sample_correction(
    request: Request,
    response: Response,
    sample_id: UUID,
    payload: SampleCorrectRequest,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Correct a sample's collection time, withdrawal volume, or withdrawal kind."""
    return run_command(
        request,
        response,
        db,
        actor,
        key,
        operation="sample.correct",
        target=("sample_id", sample_id),
        minimum_role="scientist",
        visible=lambda db, _, scoped_id: _get_scoped_observation(db, Sample, scoped_id, actor),
        body=command_body(payload),
        precondition=if_match,
        handler=lambda context, scoped_id: correct_sample(db, context, scoped_id, payload),
    )


@router.post(
    "/assay-results/{result_id}/corrections",
    response_model=RunCommandReceiptRead,
    responses=_ASSAY_UNIT_REFUSALS,
    dependencies=[Depends(require_workspace_scientist)],
)
@limiter.limit(WRITE_LIMIT)
def record_assay_correction(
    request: Request,
    response: Response,
    result_id: UUID,
    payload: AssayResultCorrectRequest,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> RunCommandReceiptRead:
    """Correct the reported value of an independent assay result."""
    with _assay_unit_refusals():
        return run_command(
            request,
            response,
            db,
            actor,
            key,
            operation="assay_result.correct",
            target=("result_id", result_id),
            minimum_role="scientist",
            visible=lambda db, _, scoped_id: _get_scoped_observation(
                db, AssayResult, scoped_id, actor
            ),
            body=command_body(payload),
            handler=lambda context, scoped_id: correct_assay_result(
                db, context, scoped_id, payload
            ),
        )


@router.get("/samples/{sample_id}/corrections", response_model=CorrectionHistoryRead)
@limiter.limit(DATA_LIMIT)
def list_sample_corrections(
    request: Request,
    sample_id: UUID,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> CorrectionHistoryRead:
    """Read the sample's corrections in revision order."""
    sample = _get_scoped_observation(db, Sample, sample_id, principal)
    return CorrectionHistoryRead.model_validate(
        {"observation_id": sample.id, "corrections": sample.correction_history}
    )


@router.get("/assay-results/{result_id}/corrections", response_model=CorrectionHistoryRead)
@limiter.limit(DATA_LIMIT)
def list_assay_corrections(
    request: Request,
    result_id: UUID,
    principal: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> CorrectionHistoryRead:
    """Read the assay result's corrections in revision order."""
    result = _get_scoped_observation(db, AssayResult, result_id, principal)
    return CorrectionHistoryRead.model_validate(
        {"observation_id": result.id, "corrections": result.correction_history}
    )
