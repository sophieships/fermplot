"""Endpoints for unit inspection and conversion metadata management."""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.refusals import (
    TEXT,
    coded_refusal,
    refusal_responses,
    validation_responses,
)
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, TargetType, Unit
from app.schemas.auth import Principal
from app.schemas.units import UnitChainItem, UnitDetailResponse, UnitResponse, UnitUpdate
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import CatalogueTooLarge, _InvalidChain
from app.services.gas_flow_check import validate_gas_catalog
from app.services.global_commands import run_global_command
from app.services.scientific_rate_units import (
    load_rate_units,
    lock_rate_catalogue_write,
    validate_rate_units,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_FACTOR_NOT_POSITIVE = "conversion_factor_not_positive"
_GAS_CATALOG_INVALID = "gas_catalog_invalid"
_UNIT_MISSING = refusal_responses(404, "No such unit", coded_refusal("unit_not_found"))


def _build_base_unit_chain(unit: Unit) -> list[UnitChainItem]:
    chain: list[UnitChainItem] = []
    seen: set[UUID] = set()
    current = unit.base_unit

    while current is not None:
        if current.id in seen:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"code": "unit_base_chain_cycle"},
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


def _rate_refusal(exc: ValueError) -> Refusal:
    if isinstance(exc, CatalogueTooLarge):
        return Refusal(RefusalKind.INVALID, "rate_catalogue_too_large", message=str(exc))
    if isinstance(exc, _InvalidChain):
        issue = exc.issue
        return Refusal(
            RefusalKind.INVALID,
            "unit_chain_invalid",
            message=issue.detail,
            reason=issue.code,
            unit_id=issue.reference,
        )
    return Refusal(RefusalKind.INVALID, "rate_unit_invalid", message=str(exc))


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
            detail={"code": "unit_not_found"},
        )
    return unit


def _validate_new_base_unit(unit: Unit, base_unit: Unit | None) -> None:
    if base_unit is None:
        return
    if base_unit.id == unit.id:
        raise Refusal(
            RefusalKind.INVALID,
            "unit_base_is_self",
            message="A unit cannot use itself as its base unit.",
        )
    if base_unit.unit_type != unit.unit_type:
        raise Refusal(
            RefusalKind.INVALID,
            "unit_type_mismatch",
            message="A unit and its base unit must have the same type.",
            unit_type=unit.unit_type,
            base_unit_type=base_unit.unit_type,
        )

    current = base_unit
    seen: set[UUID] = set()
    while current is not None:
        if current.id in seen:
            raise Refusal(
                RefusalKind.INVALID,
                "unit_base_chain_cycle",
                message="The selected base unit already belongs to a cycle.",
            )
        if current.id == unit.id:
            raise Refusal(
                RefusalKind.INVALID,
                "unit_base_cycle",
                message="The selected base unit would create a cycle.",
            )
        seen.add(current.id)
        if current.base_unit_id is not None and current.base_unit is None:
            raise Refusal(
                RefusalKind.INVALID,
                "unit_base_orphaned",
                message="A unit in the selected base chain has a missing base unit.",
                symbol=current.symbol,
            )
        current = current.base_unit


@router.get("/units", response_model=list[UnitResponse])
@limiter.limit(DATA_LIMIT)
def list_units(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[UnitResponse]:
    """List all units and their conversion metadata."""
    del actor
    units = db.query(Unit).order_by(Unit.unit_type, Unit.symbol).all()
    return [UnitResponse.model_validate(unit) for unit in units]


@router.get("/units/{unit_id}", response_model=UnitDetailResponse, responses=_UNIT_MISSING)
@limiter.limit(DATA_LIMIT)
def get_unit(
    request: Request,
    unit_id: UUID,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> UnitDetailResponse:
    """Return a unit plus its base-unit chain."""
    del actor
    return _serialize_unit_detail(_get_unit_or_404(unit_id, db))


@contextmanager
def _persistence_errors(unit_id: UUID) -> Generator[None]:
    try:
        yield
    except IntegrityError as exc:
        logger.warning("Integrity error updating unit %s: %s", unit_id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "unit_update_conflict"},
        ) from exc
    except DataError as exc:
        logger.warning("Data error updating unit %s: %s", unit_id, exc)
        raise Refusal(
            RefusalKind.INVALID,
            "unit_update_invalid",
            message="The unit update contains values the catalog cannot store.",
        ) from exc
    except SQLAlchemyError as exc:
        logger.error("Unexpected DB error updating unit %s", unit_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "unit_update_failed"},
        ) from exc


def _stage_unit_update(
    db: Session, unit_id: UUID, update: UnitUpdate, audit: AuditContext, deadline: float
) -> UnitDetailResponse:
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
                detail={"code": "base_unit_not_found"},
            )
        unit.base_unit = base_unit
        unit.base_unit_id = base_unit_id

    if "conversion_factor" in payload:
        unit.set_conversion_factor(update.factor_ratio)
    if "conversion_offset" in payload:
        unit.set_conversion_offset(update.offset_ratio)

    after = _conversion_snapshot(unit)
    with db.no_autoflush:
        catalog = None
        if after != before:
            catalog = {item.id: item for item in db.scalars(select(Unit))}
            # A move into the molar-flow tree must name the symbol even across unit types.
            if problems := validate_gas_catalog(catalog):
                raise Refusal(RefusalKind.INVALID, _GAS_CATALOG_INVALID, units=problems)
        if "base_unit_id" in payload:
            _validate_new_base_unit(unit, unit.base_unit)
        if unit.base_unit_id is not None and unit.conversion_factor_ratio is None:
            raise Refusal(
                RefusalKind.INVALID,
                "conversion_factor_required",
                message="A unit with a base unit requires a conversion factor.",
            )
        if catalog is None:
            return _serialize_unit_detail(unit)
        try:
            validate_rate_units(load_rate_units(db), catalog, deadline=deadline)
        except ValueError as exc:
            raise _rate_refusal(exc) from exc
    db.flush()
    log_event(
        db,
        ctx=audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.UNIT,
        target_id=str(unit.id),
        before=before,
        after=after,
        strict=True,
    )
    db.refresh(unit)
    return _serialize_unit_detail(unit)


@router.put(
    "/units/{unit_id}",
    response_model=UnitDetailResponse,
    responses={
        **validation_responses(
            coded_refusal(
                _FACTOR_NOT_POSITIVE, field={"type": "string", "const": "conversion_factor"}
            ),
            coded_refusal(_GAS_CATALOG_INVALID, units={"type": "array", "items": TEXT}),
            coded_refusal("unit_base_is_self", message=TEXT),
            coded_refusal("unit_type_mismatch", message=TEXT, unit_type=TEXT, base_unit_type=TEXT),
            coded_refusal("unit_base_chain_cycle", message=TEXT),
            coded_refusal("unit_base_cycle", message=TEXT),
            coded_refusal("unit_base_orphaned", message=TEXT, symbol=TEXT),
            coded_refusal("unit_update_invalid", message=TEXT),
            coded_refusal("conversion_factor_required", message=TEXT),
            coded_refusal("rate_catalogue_too_large", message=TEXT),
            coded_refusal("unit_chain_invalid", message=TEXT, reason=TEXT, unit_id=TEXT),
            coded_refusal("rate_unit_invalid", message=TEXT),
        ),
        **refusal_responses(
            404,
            "No such unit, or no such base unit",
            coded_refusal("unit_not_found"),
            coded_refusal("base_unit_not_found"),
        ),
    },
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_unit(
    request: Request,
    unit_id: UUID,
    update: UnitUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> UnitDetailResponse:
    """Update the conversion metadata for a unit."""
    if update.factor_ratio is not None and update.factor_ratio <= 0:
        raise Refusal(RefusalKind.INVALID, _FACTOR_NOT_POSITIVE, field="conversion_factor")
    audit = AuditContext.from_request(request, actor)
    return run_global_command(
        db,
        actor,
        audit_operation="unit.update",
        handler=lambda deadline: _stage_unit_update(db, unit_id, update, audit, deadline),
        errors=_persistence_errors(unit_id),
    )
