"""Workspace experiment discovery and guarded study authoring."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.authorization import (
    active_workspace,
    get_authorization_context,
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import (
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    Run,
    User,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.schemas.experiments import (
    ExperimentListResponse,
    ExperimentRead,
    ExperimentStatusFilter,
    ExperimentDetail,
    ExperimentOwnerOption,
    ExperimentOwnersResponse,
    ExperimentFacetsResponse,
    ExperimentOwner,
    ExperimentPredecessor,
    ExperimentCreate,
    ExperimentPatch,
    ExperimentActivityResponse,
    ExperimentChangeRead,
    CommandReceiptRead,
    CommandResultRead,
)
from app.schemas.runs import ARCHIVED_RUN_STATUS

from app.core.commands import COMMAND_CACHE_CONTROL, require_idempotency_key, versioned_etag
from app.services.audit_context import AuditContext
from app.schemas.capabilities import CapabilityName
from app.services.command_receipts import (
    CommandBusyError,
    CommandContext,
    CommandOutcome,
    CommandResult,
    CommandRequest,
    IdempotencyKeyMismatchError,
    PreconditionFailedError,
    PreconditionRequiredError,
    execute_command,
)
from app.services.experiments import (
    check_references,
    create_experiment,
    update_experiment,
    visible_experiment,
)
from app.services.scientific_catalog import CatalogueEpochChanged

router = APIRouter()


def _run_count_column():
    """Count each experiment's non-archived runs as one correlated subquery.

    Matched on both halves of the composite FK so the count stays workspace-local if the
    FK is ever narrowed. Archived runs are excluded to match run discovery (#473): the
    count sits next to a link to ``/runs?experiment_id=``.
    """
    return (
        select(func.count(Run.id))
        .where(
            Run.experiment_id == Experiment.id,
            Run.workspace_id == Experiment.workspace_id,
            Run.status != ARCHIVED_RUN_STATUS,
        )
        .correlate(Experiment)
        .scalar_subquery()
        .label("run_count")
    )


def _unit_count_column(*, bound: bool):
    query = select(func.count(ExperimentDesignUnit.id)).where(
        ExperimentDesignUnit.experiment_id == Experiment.id,
        ExperimentDesignUnit.workspace_id == Experiment.workspace_id,
        ExperimentDesignUnit.retired_at.is_(None),
    )
    if bound:
        query = query.where(ExperimentDesignUnit.current_run_id.is_not(None))
    return query.correlate(Experiment).scalar_subquery()


def _experiment_read(
    experiment: Experiment, run_count: int, planned_unit_count: int, bound_unit_count: int
) -> ExperimentRead:
    return ExperimentRead(
        id=experiment.id,
        name=experiment.name,
        description=experiment.description,
        status=experiment.status,
        run_count=run_count,
        created_at=experiment.created_at,
        updated_at=experiment.updated_at,
        objective=experiment.objective,
        experiment_type=experiment.experiment_type,
        program=experiment.program,
        legacy_status=experiment.legacy_status,
        owner_membership_id=experiment.owner_membership_id,
        predecessor_id=experiment.predecessor_id,
        record_revision=str(experiment.record_revision),
        context_revision=str(experiment.context_revision),
        planned_unit_count=planned_unit_count,
        bound_unit_count=bound_unit_count,
        started_at=experiment.started_at,
        completed_at=experiment.completed_at,
        archived_at=experiment.archived_at,
        archived_from_status=experiment.archived_from_status,
    )


@router.get(
    "/experiments",
    response_model=ExperimentListResponse,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_experiments(
    request: Request,
    response: Response,
    status: ExperimentStatusFilter | None = Query(None),
    search: str | None = Query(None, min_length=1, max_length=255),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List workspace experiments, newest first, with their run counts."""
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    query = scope_workspace_query(db.query(Experiment), Experiment.workspace_id, actor)
    if status is not None:
        query = query.filter(Experiment.status == status)
    if search is not None:
        # Same escaping as run discovery: a literal `%` or `_` in a name is a character, not
        # a wildcard.
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(
            or_(
                Experiment.name.ilike(pattern, escape="\\"),
                Experiment.description.ilike(pattern, escape="\\"),
                Experiment.objective.ilike(pattern, escape="\\"),
                Experiment.program.ilike(pattern, escape="\\"),
            )
        )

    # Counted before the per-experiment subquery column is added, so COUNT never carries it.
    total = query.count()
    rows = (
        query.add_columns(
            _run_count_column(), _unit_count_column(bound=False), _unit_count_column(bound=True)
        )
        .order_by(Experiment.created_at.desc(), Experiment.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return ExperimentListResponse(
        experiments=[
            _experiment_read(experiment, run_count, planned, bound)
            for experiment, run_count, planned, bound in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


def _trimmed_discovery_search(search: str | None) -> str | None:
    if search is None:
        return None
    normalized = search.strip()
    if not normalized:
        raise HTTPException(status_code=422, detail={"code": "search_invalid"})
    return normalized


@router.get(
    "/experiments/owners",
    response_model=ExperimentOwnersResponse,
    operation_id="list_experiment_owners",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_experiment_owners(
    request: Request,
    response: Response,
    search: str | None = Query(None, min_length=1, max_length=255),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List active human owner candidates in the selected workspace."""
    search = _trimmed_discovery_search(search)
    query = (
        db.query(WorkspaceMembership.id, User.display_name, User.email)
        .join(User, User.id == WorkspaceMembership.user_id)
        .filter(
            WorkspaceMembership.workspace_id == active_workspace(actor).id,
            WorkspaceMembership.is_active.is_(True),
            User.is_active.is_(True),
        )
    )
    if search is not None:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(
            or_(
                User.display_name.ilike(f"%{escaped}%", escape="\\"),
                User.email.ilike(f"%{escaped}%", escape="\\"),
            )
        )
    total = query.count()
    rows = (
        query.order_by(User.display_name, WorkspaceMembership.id).offset(offset).limit(limit).all()
    )
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    return ExperimentOwnersResponse(
        owners=[
            ExperimentOwnerOption(
                membership_id=row.id, display_name=row.display_name, email=row.email
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/experiments/facets",
    response_model=ExperimentFacetsResponse,
    operation_id="list_experiment_facets",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_experiment_facets(
    request: Request,
    response: Response,
    search: str | None = Query(None, min_length=1, max_length=120),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """List existing workspace programs without requiring a catalog entry."""
    search = _trimmed_discovery_search(search)
    query = (
        db.query(Experiment.program)
        .filter(
            Experiment.workspace_id == active_workspace(actor).id, Experiment.program.is_not(None)
        )
        .distinct()
    )
    if search is not None:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(Experiment.program.ilike(f"%{escaped}%", escape="\\"))
    total = query.count()
    rows = query.order_by(Experiment.program).offset(offset).limit(limit).all()
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    return ExperimentFacetsResponse(
        programs=[row.program for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/experiments/{experiment_id}",
    response_model=ExperimentDetail,
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_experiment(
    request: Request,
    experiment_id: UUID,
    response: Response,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Get one workspace experiment and its run count."""
    row = (
        scope_workspace_query(db.query(Experiment), Experiment.workspace_id, actor)
        .add_columns(
            _run_count_column(), _unit_count_column(bound=False), _unit_count_column(bound=True)
        )
        .filter(Experiment.id == experiment_id)
        .first()
    )
    if row is None:
        raise workspace_not_found("Experiment not found")
    experiment, run_count, planned, bound = row
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["ETag"] = versioned_etag(
        "experiment", experiment.id, experiment.record_revision
    )
    owner = None
    if experiment.owner_membership_id is not None:
        membership = (
            db.query(WorkspaceMembership, User)
            .join(User, User.id == WorkspaceMembership.user_id)
            .filter(
                WorkspaceMembership.id == experiment.owner_membership_id,
                WorkspaceMembership.workspace_id == experiment.workspace_id,
            )
            .first()
        )
        if membership is not None:
            member, user = membership
            owner = ExperimentOwner(
                membership_id=member.id,
                display_name=user.display_name,
                is_active=member.is_active and user.is_active,
            )
    predecessor = None
    if experiment.predecessor_id is not None:
        previous = visible_experiment(db, experiment.workspace_id, experiment.predecessor_id)
        predecessor = ExperimentPredecessor(
            id=previous.id, name=previous.name, status=previous.status
        )
    return ExperimentDetail(
        **_experiment_read(experiment, run_count, planned, bound).model_dump(),
        owner=owner,
        predecessor=predecessor,
    )


def _create_visibility(
    body: ExperimentCreate,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    check_references(db, active_workspace(actor).id, body.model_dump(mode="json"))


def _patch_visibility(
    experiment_id: UUID,
    body: ExperimentPatch,
    actor: Principal = Depends(get_authorization_context),
    db: Session = Depends(get_db),
) -> None:
    workspace_id = active_workspace(actor).id
    visible_experiment(db, workspace_id, experiment_id)
    check_references(db, workspace_id, body.model_dump(mode="json", exclude_unset=True))


@contextmanager
def command_http_errors() -> Iterator[None]:
    """Translate typed command outcomes into their stable HTTP responses."""
    try:
        yield
    except CommandBusyError as exc:
        raise HTTPException(
            status_code=409, detail={"code": "command_busy"}, headers={"Retry-After": "1"}
        ) from exc
    except CatalogueEpochChanged as exc:
        raise HTTPException(
            status_code=409, detail={"code": "scientific_catalogue_changed"},
            headers={"Retry-After": "1"},
        ) from exc
    except IdempotencyKeyMismatchError as exc:
        raise HTTPException(status_code=409, detail={"code": "idempotency_key_mismatch"}) from exc
    except PreconditionRequiredError as exc:
        raise HTTPException(status_code=428, detail={"code": "precondition_required"}) from exc
    except PreconditionFailedError as exc:
        raise HTTPException(
            status_code=412,
            detail={
                "code": "precondition_failed",
                "current_record_revision": str(exc.current_record_revision),
                "etag": exc.etag,
            },
        ) from exc


def run_scoped_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    *,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None],
    minimum_role: str,
    capability: CapabilityName,
) -> CommandOutcome:
    """Execute one guarded command and translate its typed outcomes to HTTP errors."""
    with command_http_errors():
        return execute_command(
            db,
            capability=capability,
            actor=actor,
            audit=AuditContext.from_request(request, actor),
            minimum_role=minimum_role,
            request=command,
            check_visibility=check_visibility,
            handler=handler,
        )


def _command_response(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    experiment_id: UUID | None = None,
    *,
    handler: Callable[[CommandContext], CommandResult] | None = None,
    design_visibility: Callable[[], None] | None = None,
    minimum_role: str = "scientist",
    capability: CapabilityName = "planning",
) -> CommandReceiptRead:
    def check_visibility():
        workspace_id = active_workspace(actor).id
        if experiment_id is not None:
            visible_experiment(db, workspace_id, experiment_id)
        check_references(db, workspace_id, dict(command.body))
        if design_visibility is not None:
            design_visibility()

    outcome = run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=handler
        or (
            lambda context: (
                create_experiment(db, context)
                if experiment_id is None
                else update_experiment(db, context, experiment_id)
            )
        ),
        check_visibility=check_visibility,
        minimum_role=minimum_role,
        capability=capability,
    )
    receipt = outcome.receipt
    response.status_code = receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers["Command-Receipt-ID"] = str(receipt.id)
    response.headers["ETag"] = versioned_etag(
        "experiment", receipt.result_id, receipt.result_record_revision
    )
    if outcome.replayed:
        response.headers["Command-Replayed"] = "true"
    if receipt.status_code == 201:
        response.headers["Location"] = f"/api/experiments/{receipt.result_id}"
    return CommandReceiptRead(
        receipt_id=receipt.id,
        operation=receipt.operation,
        idempotency_key=receipt.idempotency_key,
        status_code=receipt.status_code,
        committed_at=receipt.committed_at,
        result=CommandResultRead(
            kind=receipt.result_kind,
            id=receipt.result_id,
            record_revision=str(receipt.result_record_revision),
            context_revision=str(receipt.result_context_revision),
        ),
    )


@router.post(
    "/experiments",
    response_model=CommandReceiptRead,
    operation_id="create_experiment",
    status_code=201,
    dependencies=[Depends(_create_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def post_experiment(
    request: Request,
    response: Response,
    body: ExperimentCreate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Create a planned study and return its retained command receipt."""
    return _command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.create",
            idempotency_key=key,
            path={},
            body=body.model_dump(mode="json"),
        ),
    )


@router.patch(
    "/experiments/{experiment_id}",
    response_model=CommandReceiptRead,
    operation_id="update_experiment",
    dependencies=[Depends(_patch_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def patch_experiment(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ExperimentPatch,
    key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
):
    """Edit study metadata at an expected revision and return a retained receipt."""
    return _command_response(
        request,
        response,
        db,
        actor,
        CommandRequest(
            operation="experiment.update",
            idempotency_key=key,
            path={"experiment_id": str(experiment_id)},
            body=body.model_dump(mode="json", exclude_unset=True),
            precondition=if_match,
        ),
        experiment_id,
    )


@router.get(
    "/experiments/{experiment_id}/activity",
    response_model=ExperimentActivityResponse,
    operation_id="list_experiment_activity",
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_experiment_activity(
    request: Request,
    response: Response,
    experiment_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
):
    """Read a bounded page of immutable authored changes within one workspace."""
    workspace_id = active_workspace(actor).id
    visible_experiment(db, workspace_id, experiment_id)
    query = db.query(ExperimentChange).filter(
        ExperimentChange.workspace_id == workspace_id,
        ExperimentChange.experiment_id == experiment_id,
    )
    total = query.count()
    rows = query.order_by(ExperimentChange.record_revision.desc()).offset(offset).limit(limit).all()
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    return ExperimentActivityResponse(
        changes=[
            ExperimentChangeRead(
                id=row.id,
                sequence=str(row.record_revision),
                operation=row.operation,
                actor=row.actor_name,
                actor_principal_id=row.actor_principal_id,
                reason=row.reason,
                request_id=row.request_id,
                receipt_id=row.receipt_id,
                record_revision=str(row.record_revision),
                context_revision=str(row.context_revision),
                changed_fields=sorted(row.after_snapshot),
                before=row.before_snapshot,
                after=row.after_snapshot,
                digest=row.digest,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
