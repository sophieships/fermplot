"""Endpoints that list, read, create and edit the organism catalogue."""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.listing import Offset, escape_like
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.db.seeds.od_dry_weight_factors import DRY_WEIGHT_FACTORS
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, Organism, TargetType
from app.schemas.auth import Principal
from app.schemas.od_dry_weight_factors import (
    DryWeightFactorRange,
    DryWeightFactorRead,
    DryWeightFactorsResponse,
)
from app.schemas.organisms import (
    OrganismCreate,
    OrganismListResponse,
    OrganismRead,
    OrganismUpdate,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_receipts import advisory_lock_key
from app.services.global_commands import lock_catalog, run_global_command

router = APIRouter()

_CATALOG_LOCK = advisory_lock_key("organism_catalog")
ORGANISM_NOT_FOUND = "organism_not_found"
_NOT_FOUND = refusal_responses(404, "No organism has this code", coded_refusal(ORGANISM_NOT_FOUND))
_NAME_TAKEN = coded_refusal("organism_name_taken", scientific_name=TEXT)
_TAXONOMY_ID_TAKEN = coded_refusal("organism_taxonomy_id_taken", ncbi_taxonomy_id=INTEGER)


def _organism_or_404(db: Session, organism_code: str) -> Organism:
    organism = db.get(Organism, organism_code)
    if organism is None:
        raise Refusal(RefusalKind.NOT_FOUND, ORGANISM_NOT_FOUND)
    return organism


def _snapshot(organism: Organism) -> dict[str, object]:
    return {
        "code": organism.code,
        "scientific_name": organism.scientific_name,
        "ncbi_taxonomy_id": organism.ncbi_taxonomy_id,
        "is_active": organism.is_active,
    }


def _refuse_clashes(
    db: Session, code: str, scientific_name: str | None, ncbi_taxonomy_id: int | None
) -> None:
    others = select(Organism).where(Organism.code != code)
    if (
        scientific_name is not None
        and db.scalar(
            others.where(func.lower(Organism.scientific_name) == func.lower(scientific_name))
        )
        is not None
    ):
        raise Refusal(RefusalKind.CONFLICT, "organism_name_taken", scientific_name=scientific_name)
    if (
        ncbi_taxonomy_id is not None
        and db.scalar(others.where(Organism.ncbi_taxonomy_id == ncbi_taxonomy_id)) is not None
    ):
        raise Refusal(
            RefusalKind.CONFLICT, "organism_taxonomy_id_taken", ncbi_taxonomy_id=ncbi_taxonomy_id
        )


@router.get(
    "/organisms",
    response_model=OrganismListResponse,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def list_organisms(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    include_inactive: bool = Query(False),
    search: Optional[str] = Query(None, min_length=1),
    db: Session = Depends(get_db),
) -> OrganismListResponse:
    """List catalogue organisms by scientific name, active ones unless asked otherwise."""
    query = select(Organism)
    if not include_inactive:
        query = query.where(Organism.is_active.is_(True))
    if search is not None:
        pattern = f"%{escape_like(search)}%"
        query = query.where(
            or_(
                Organism.code.ilike(pattern, escape="\\"),
                Organism.scientific_name.ilike(pattern, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.order_by(Organism.scientific_name, Organism.code).offset(offset).limit(limit)
    ).all()
    return OrganismListResponse(
        organisms=[OrganismRead.model_validate(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/organisms/{organism_code}",
    response_model=OrganismRead,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_organism(
    request: Request,
    organism_code: str,
    db: Session = Depends(get_db),
) -> OrganismRead:
    """Read one organism by its code, also when it is inactive."""
    return OrganismRead.model_validate(_organism_or_404(db, organism_code))


@router.get(
    "/organisms/{organism_code}/dry-weight-factors",
    response_model=DryWeightFactorsResponse,
    responses=_NOT_FOUND,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def get_dry_weight_factors(
    request: Request,
    organism_code: str,
    db: Session = Depends(get_db),
) -> DryWeightFactorsResponse:
    """Return the organism's published factors and their range at 600 nm."""
    _organism_or_404(db, organism_code)
    rows: list[DryWeightFactorRead] = [
        row for row in DRY_WEIGHT_FACTORS if row.organism_code == organism_code
    ]
    at_600_nm = [row for row in rows if row.wavelength_nm == 600]
    published_range = None
    if at_600_nm:
        published_range = DryWeightFactorRange(
            factor_min_g_per_l_per_od=min(row.factor_min_g_per_l_per_od for row in at_600_nm),
            factor_max_g_per_l_per_od=max(row.factor_max_g_per_l_per_od for row in at_600_nm),
            count=len(at_600_nm),
        )
    return DryWeightFactorsResponse(
        organism_code=organism_code, range_600_nm=published_range, rows=rows
    )


@router.post(
    "/organisms",
    response_model=OrganismRead,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        409,
        "The code, scientific name or taxonomy identifier is already in the catalogue",
        coded_refusal("organism_code_taken", organism_code=TEXT),
        _NAME_TAKEN,
        _TAXONOMY_ID_TAKEN,
    ),
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def create_organism(
    request: Request,
    organism: OrganismCreate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> OrganismRead:
    """Add a species to the catalogue."""
    audit = AuditContext.from_request(request, actor)

    def stage(_deadline: float) -> OrganismRead:
        if db.get(Organism, organism.code) is not None:
            raise Refusal(RefusalKind.CONFLICT, "organism_code_taken", organism_code=organism.code)
        _refuse_clashes(db, organism.code, organism.scientific_name, organism.ncbi_taxonomy_id)
        row = Organism(**organism.model_dump())
        db.add(row)
        db.flush()
        log_event(
            db,
            ctx=audit,
            action=AuditAction.CREATE,
            target_type=TargetType.ORGANISM,
            target_id=row.code,
            after=_snapshot(row),
            strict=True,
        )
        db.refresh(row)
        return OrganismRead.model_validate(row)

    return run_global_command(
        db,
        actor,
        handler=stage,
        audit_operation="organism.create",
        serializer=lambda: lock_catalog(db, _CATALOG_LOCK),
    )


@router.patch(
    "/organisms/{organism_code}",
    response_model=OrganismRead,
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            409,
            "The scientific name or taxonomy identifier belongs to another organism",
            _NAME_TAKEN,
            _TAXONOMY_ID_TAKEN,
        ),
    },
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_organism(
    request: Request,
    organism_code: str,
    update: OrganismUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> OrganismRead:
    """Rename, re-identify, deactivate or reactivate one organism."""
    audit = AuditContext.from_request(request, actor)
    changes = update.model_dump(exclude_unset=True)

    def stage(_deadline: float) -> OrganismRead:
        row = _organism_or_404(db, organism_code)
        before = _snapshot(row)
        _refuse_clashes(
            db, row.code, changes.get("scientific_name"), changes.get("ncbi_taxonomy_id")
        )
        for field, value in changes.items():
            setattr(row, field, value)
        after = _snapshot(row)
        if after != before:
            db.flush()
            log_event(
                db,
                ctx=audit,
                action=AuditAction.UPDATE,
                target_type=TargetType.ORGANISM,
                target_id=row.code,
                before=before,
                after=after,
                strict=True,
            )
            db.refresh(row)
        return OrganismRead.model_validate(row)

    return run_global_command(
        db,
        actor,
        handler=stage,
        audit_operation="organism.update",
        serializer=lambda: lock_catalog(db, _CATALOG_LOCK),
    )
