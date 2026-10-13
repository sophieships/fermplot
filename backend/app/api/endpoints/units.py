"""Endpoints for unit inspection and conversion metadata management."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from app.services.scientific_rate_units import (
    lock_rate_catalogue_write, load_rate_units, validate_rate_units,
)
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, TargetType, Unit
from app.schemas.auth import Principal
from app.schemas.units import UnitChainItem, UnitDetailResponse, UnitResponse, UnitUpdate
from app.services.audit import log_event
from app.services.audit_context import AuditContext

logger = logging.getLogger(__name__)

router = APIRouter()


def _build_base_unit_chain(unit: Unit) -> list[UnitChainItem]:
    chain: list[UnitChainItem] = []
    seen: set[UUID] = set()
    current = unit.base_unit

    while current is not None:
        if current.id in seen:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unit base chain contains a cycle",
            )
        seen.add(current.id)
        chain.append(UnitChainItem.model_validate(current))
        current = current.base_unit

    return chain


def _serialize_unit_detail(unit: Unit) -> UnitDetailResponse:
    return UnitDetailResponse(
        **UnitResponse.model_validate(unit).model_dump(),
        base_unit_chain=_build_base_unit_chain(unit),
    )


def _conversion_snapshot(unit: Unit) -> dict[str, str | None]:
    return {
        "symbol": unit.symbol,
        "base_unit_id": None if unit.base_unit_id is None else str(unit.base_unit_id),
        "conversion_factor": unit.conversion_factor_exact,
        "conversion_offset": unit.conversion_offset_exact,
    }


def _get_unit_or_404(unit_id: UUID, db: Session) -> Unit:
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unit '{unit_id}' not found",
        )
    return unit


def _validate_new_base_unit(unit: Unit, base_unit: Unit | None) -> None:
    if base_unit is None:
        return
    if base_unit.id == unit.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A unit cannot use itself as its base unit",
        )
    if base_unit.unit_type != unit.unit_type:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Cannot chain unit_type '{unit.unit_type}' to '{base_unit.unit_type}'",
        )

    current = base_unit
    seen: set[UUID] = set()
    while current is not None:
        if current.id in seen:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Unit base chain contains a cycle",
            )
        if current.id == unit.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="base_unit_id would create a cycle",
            )
        seen.add(current.id)
        if current.base_unit_id is not None and current.base_unit is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unit '{current.symbol}' has orphaned base_unit_id reference",
            )
        current = current.base_unit


@router.get("/units", response_model=list[UnitResponse])
@limiter.limit(DATA_LIMIT)
def list_units(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List all units and their conversion metadata."""
    del actor
    units = db.query(Unit).order_by(Unit.unit_type, Unit.symbol).all()
    return [UnitResponse.model_validate(unit) for unit in units]


@router.get("/units/{unit_id}", response_model=UnitDetailResponse)
@limiter.limit(DATA_LIMIT)
def get_unit(
    request: Request,
    unit_id: UUID,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Return a unit plus its base-unit chain."""
    del actor
    return _serialize_unit_detail(_get_unit_or_404(unit_id, db))


@router.put(
    "/units/{unit_id}",
    response_model=UnitDetailResponse,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_unit(
    request: Request,
    unit_id: UUID,
    update: UnitUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update the conversion metadata for a unit."""
    lock_rate_catalogue_write(db)
    unit = _get_unit_or_404(unit_id, db)
    before = _conversion_snapshot(unit)
    payload = update.model_dump(exclude_unset=True)

    if "base_unit_id" in payload:
        base_unit_id = payload["base_unit_id"]
        base_unit = db.get(Unit, base_unit_id) if base_unit_id is not None else None
        if base_unit_id is not None and base_unit is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Unit '{base_unit_id}' not found",
            )
        _validate_new_base_unit(unit, base_unit)
        unit.base_unit = base_unit
        unit.base_unit_id = base_unit_id

    if "conversion_factor" in payload:
        unit.set_conversion_factor(update.factor_ratio)
    if "conversion_offset" in payload:
        unit.set_conversion_offset(update.offset_ratio)

    if unit.base_unit_id is not None and unit.conversion_factor_ratio is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="conversion_factor is required when base_unit_id is set",
        )

    try:
        with db.no_autoflush:
            validate_rate_units(load_rate_units(db),
                                {item.id: item for item in db.scalars(select(Unit))})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        db.flush()
        log_event(
            db,
            ctx=AuditContext.from_request(request, actor),
            action=AuditAction.UPDATE,
            target_type=TargetType.UNIT,
            target_id=str(unit.id),
            before=before,
            after=_conversion_snapshot(unit),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Integrity error updating unit %s: %s", unit_id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unit update conflicts with existing data",
        ) from exc
    except DataError as exc:
        db.rollback()
        logger.warning("Data error updating unit %s: %s", unit_id, exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid data for unit update",
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("Unexpected DB error updating unit %s", unit_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to persist unit update",
        ) from exc
    db.refresh(unit)
    return _serialize_unit_detail(unit)
