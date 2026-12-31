"""Workspace experiment discovery and guarded study authoring."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Label
from sqlalchemy.sql.selectable import ScalarSelect

from app.api.admission import get_scientific_db
from app.api.command_routes import private_refusals
from app.api.experiment_commands import experiment_command_response
from app.api.refusals import (
    OWNER_MEMBERSHIP_UNAVAILABLE,
    TEXT,
    coded_refusal,
    coded_validation_responses,
    validation_responses,
)
from app.auth import (
    active_workspace,
    get_authorization_context,
    optional_idempotency_key,
    require_idempotency_key,
    require_workspace_scientist,
    require_workspace_viewer,
    scope_workspace_query,
    workspace_not_found,
)
from app.core.experiment_status import ExperimentStatus
from app.core.listing import Offset, escape_like
from app.core.rate_limit import DATA_LIMIT, limiter
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.roles import WORKSPACE_ROLES, role_at_least
from app.kernel.wire import NO_STORE, versioned_etag
from app.models.domain import (
    CommandReceipt,
    DelegatedCredential,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    Note,
    Role,
    Run,
    User,
    WorkspaceMembership,
    experiment_editable,
)
from app.schemas.auth import Principal
from app.schemas.experiments import (
    CommandReceiptRead,
    ExperimentActivityResponse,
    ExperimentChangeRead,
    ExperimentCreate,
    ExperimentDetail,
    ExperimentFacetsResponse,
    ExperimentListResponse,
    ExperimentOwner,
    ExperimentOwnerOption,
    ExperimentOwnersResponse,
    ExperimentPatch,
    ExperimentPredecessor,
    ExperimentRead,
)
from app.services.command_receipts import (
    CommandRequest,
)
from app.services.completion_responses import completion_warnings
from app.services.experiments import (
    check_references,
    visible_experiment,
)

router = APIRouter()


def _run_count_column() -> Label[int]:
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


def _unit_count_column(*, bound: bool) -> ScalarSelect[int]:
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
    archived_from = experiment.archived_from_status
    if archived_from not in (None, "planned", "active", "completed"):
        raise ValueError(f"Unexpected archived_from_status {archived_from!r}")
    return ExperimentRead(
        id=experiment.id,
        name=experiment.name,
        description=experiment.description,
        status=experiment.status,
        editable=experiment_editable(experiment.status),
        run_count=run_count,
        created_at=experiment.created_at,
        updated_at=experiment.updated_at,
        objective=experiment.objective,
        experiment_type=experiment.experiment_type,
        program=experiment.program,
        owner_membership_id=experiment.owner_membership_id,
        predecessor_id=experiment.predecessor_id,
        record_revision=str(experiment.record_revision),
        context_revision=str(experiment.context_revision),
        planned_unit_count=planned_unit_count,
        bound_unit_count=bound_unit_count,
        started_at=experiment.started_at,
        completed_at=experiment.completed_at,
        archived_at=experiment.archived_at,
        archived_from_status=archived_from,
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
    status: list[ExperimentStatus] | None = Query(None),
    search: str | None = Query(None, min_length=1, max_length=255),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ExperimentListResponse:
    """List workspace experiments, newest first, with their run counts."""
    response.headers.update(NO_STORE)
    query = scope_workspace_query(db.query(Experiment), Experiment.workspace_id, actor)
    if status is not None:
        query = query.filter(Experiment.status.in_(status))
    if search is not None:
        pattern = f"%{escape_like(search)}%"
        query = query.filter(
            or_(
                Experiment.name.ilike(pattern, escape="\\"),
                Experiment.description.ilike(pattern, escape="\\"),
                Experiment.objective.ilike(pattern, escape="\\"),
                Experiment.program.ilike(pattern, escape="\\"),
                select(Note.id)
                .where(
                    Note.workspace_id == Experiment.workspace_id,
                    Note.experiment_id == Experiment.id,
                    Note.text.ilike(pattern, escape="\\"),
                )
                .exists()
                if actor.delegated is None
                else false(),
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
        raise Refusal(
            RefusalKind.INVALID,
            "search_invalid",
            message="Enter a search term that contains a non-whitespace character.",
        )
    return normalized


@router.get(
    "/experiments/owners",
    response_model=ExperimentOwnersResponse,
    operation_id="list_experiment_owners",
    responses=coded_validation_responses("search_invalid", message=TEXT),
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_experiment_owners(
    request: Request,
    response: Response,
    search: str | None = Query(None, min_length=1, max_length=255),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ExperimentOwnersResponse:
    """List active human scientists and admins of the selected workspace as owner candidates."""
    search = _trimmed_discovery_search(search)
    owner_roles = [role for role in WORKSPACE_ROLES if role_at_least(role, "scientist")]
    query = (
        db.query(WorkspaceMembership.id, User.display_name)
        .join(User, User.id == WorkspaceMembership.user_id)
        .join(Role, Role.id == WorkspaceMembership.role_id)
        .filter(
            WorkspaceMembership.workspace_id == active_workspace(actor).id,
            WorkspaceMembership.is_active.is_(True),
            User.is_active.is_(True),
            Role.name.in_(owner_roles),
        )
    )
    if search is not None:
        query = query.filter(User.display_name.ilike(f"%{escape_like(search)}%", escape="\\"))
    total = query.count()
    rows = (
        query.order_by(User.display_name, WorkspaceMembership.id).offset(offset).limit(limit).all()
    )
    response.headers.update(NO_STORE)
    return ExperimentOwnersResponse(
        owners=[
            ExperimentOwnerOption(membership_id=row.id, display_name=row.display_name)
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
    responses=coded_validation_responses("search_invalid", message=TEXT),
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_experiment_facets(
    request: Request,
    response: Response,
    search: str | None = Query(None, min_length=1, max_length=120),
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ExperimentFacetsResponse:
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
        query = query.filter(Experiment.program.ilike(f"%{escape_like(search)}%", escape="\\"))
    total = query.count()
    rows = query.order_by(Experiment.program).offset(offset).limit(limit).all()
    response.headers.update(NO_STORE)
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
    include_completion_warnings: bool = False,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> ExperimentDetail:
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
        raise workspace_not_found()
    experiment, run_count, planned, bound = row
    response.headers.update(NO_STORE)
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
    detail = ExperimentDetail(
        **_experiment_read(experiment, run_count, planned, bound).model_dump(),
        owner=owner,
        predecessor=predecessor,
    )
    if include_completion_warnings:
        with private_refusals():
            detail.completion_warnings = completion_warnings(db, experiment)
    return detail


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


@router.post(
    "/experiments",
    response_model=CommandReceiptRead,
    operation_id="create_experiment",
    responses=validation_responses(OWNER_MEMBERSHIP_UNAVAILABLE),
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
) -> CommandReceiptRead:
    """Create a planned study and return its retained command receipt."""
    return experiment_command_response(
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
    responses=validation_responses(
        OWNER_MEMBERSHIP_UNAVAILABLE,
        coded_refusal("predecessor_invalid", message=TEXT),
    ),
    dependencies=[Depends(_patch_visibility), Depends(require_workspace_scientist)],
)
@limiter.limit(DATA_LIMIT)
def patch_experiment(
    request: Request,
    response: Response,
    experiment_id: UUID,
    body: ExperimentPatch,
    key: str | None = Depends(optional_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
    actor: Principal = Depends(require_workspace_scientist),
    db: Session = Depends(get_db),
) -> CommandReceiptRead:
    """Edit study metadata at an expected revision and return a retained receipt."""
    return experiment_command_response(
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
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> ExperimentActivityResponse:
    """Read a bounded page of immutable authored changes within one workspace."""
    workspace_id = active_workspace(actor).id
    visible_experiment(db, workspace_id, experiment_id)
    query = db.query(ExperimentChange).filter(
        ExperimentChange.workspace_id == workspace_id,
        ExperimentChange.experiment_id == experiment_id,
    )
    total = query.count()
    rows = (
        query.outerjoin(
            CommandReceipt,
            (CommandReceipt.id == ExperimentChange.receipt_id)
            & (CommandReceipt.workspace_id == workspace_id),
        )
        .outerjoin(
            DelegatedCredential,
            (DelegatedCredential.id == CommandReceipt.delegated_credential_id)
            & (DelegatedCredential.workspace_id == workspace_id),
        )
        .add_columns(DelegatedCredential.name)
        .order_by(ExperimentChange.record_revision.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    response.headers.update(NO_STORE)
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
                delegated_credential_name=credential_name,
                record_revision=str(row.record_revision),
                context_revision=str(row.context_revision),
                changed_fields=sorted(row.after_snapshot),
                before=row.before_snapshot,
                after=row.after_snapshot,
                digest=row.digest,
                created_at=row.created_at,
            )
            for row, credential_name in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
