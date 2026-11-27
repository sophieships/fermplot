"""Endpoints that list the species catalogue."""

from collections.abc import Sequence
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.listing import Offset, escape_like
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import Species
from app.schemas.species import SpeciesListResponse, SpeciesPartRead, SpeciesRead
from app.services.species import FIELDS, name_matches, numbers

router = APIRouter()


def _read(db: Session, rows: Sequence[Species]) -> list[SpeciesRead]:
    computed = numbers(db, rows)
    return [
        SpeciesRead(
            **{field: getattr(row, field) for field in FIELDS},
            gives=[
                SpeciesPartRead(
                    species=part.species, moles=part.moles, grams_per_gram=part.grams_per_gram
                )
                for part in computed[row.code].gives
            ],
            molar_mass=computed[row.code].molar_mass,
            degree_of_reduction=computed[row.code].degree_of_reduction,
            version=row.current_version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    ]


@router.get(
    "/species",
    response_model=SpeciesListResponse,
    dependencies=[Depends(require_auth)],
)
@limiter.limit(DATA_LIMIT)
def list_species(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: Offset = 0,
    search: Optional[str] = Query(None, min_length=1),
    name: Optional[str] = Query(None, min_length=1, max_length=200),
    db: Session = Depends(get_db),
):
    """List catalogue species by name; ``name`` finds the row a code or any of its names names."""
    query = select(Species)
    if search is not None:
        pattern = f"%{escape_like(search)}%"
        query = query.where(
            or_(
                Species.code.ilike(pattern, escape="\\"),
                Species.name.ilike(pattern, escape="\\"),
            )
        )
    if name is not None:
        query = query.where(name_matches(name))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.order_by(Species.name, Species.code).offset(offset).limit(limit)
    ).all()
    return SpeciesListResponse(
        species=_read(db, rows), total=total or 0, limit=limit, offset=offset
    )
