"""Endpoints that list, create and edit the species catalogue."""

from collections.abc import Sequence
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.refusals import INTEGER, TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.listing import Offset, escape_like
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.db.seeds.biomass_compositions import BIOMASS_COMPOSITIONS
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, Species, TargetType
from app.schemas.auth import Principal
from app.schemas.species import (
    SpeciesCreate,
    SpeciesListResponse,
    SpeciesPartRead,
    SpeciesRead,
    SpeciesUpdate,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.global_commands import lock_catalog, run_global_command
from app.services.species import (
    CATALOG_LOCK,
    FIELDS,
    SPECIES_NOT_FOUND,
    name_matches,
    numbers,
    parts_of,
    snapshot,
    stage_species,
    stage_species_revision,
)
from app.services.species_rules import Parts

router = APIRouter()

_PART = {"part": TEXT}
_NOT_FOUND = refusal_responses(404, "No species has this code", coded_refusal(SPECIES_NOT_FOUND))
_TAKEN = (
    coded_refusal("species_name_taken", name=TEXT),
    coded_refusal("species_inchikey_taken", inchikey=TEXT),
    coded_refusal("species_pubchem_cid_taken", pubchem_cid=INTEGER),
)
_INVALID = validation_responses(
    coded_refusal(
        "species_formula_invalid", formula=TEXT, token=TEXT, position=INTEGER, reason=TEXT
    ),
    coded_refusal("species_ash_fraction_not_allowed"),
    coded_refusal("species_formula_with_fractions"),
    coded_refusal("species_fraction_source_mismatch"),
    coded_refusal("species_fractions_above_one"),
    coded_refusal("species_charge_without_formula"),
    coded_refusal("species_parts_without_formula"),
    coded_refusal("species_part_is_itself", **_PART),
    coded_refusal("species_part_unknown", **_PART),
    coded_refusal("species_part_without_formula", **_PART),
    coded_refusal("species_part_exceeds_ingredient", **_PART, message=TEXT),
    coded_refusal("species_parts_unbalanced", species=TEXT, element=TEXT),
)


def _species_or_404(db: Session, species_code: str) -> Species:
    row = db.get(Species, species_code)
    if row is None:
        raise Refusal(RefusalKind.NOT_FOUND, SPECIES_NOT_FOUND)
    return row


def _read(db: Session, rows: Sequence[Species]) -> list[SpeciesRead]:
    computed = numbers(db, rows)
    return [
        SpeciesRead(
            **{field: getattr(row, field) for field in FIELDS},
            citation=BIOMASS_COMPOSITIONS.get(row.code),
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


def _parts(gives: list[dict[str, Any]]) -> Parts:
    return tuple(sorted((part["species"], part["moles"]) for part in gives))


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
) -> SpeciesListResponse:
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
    rows = db.scalars(query.order_by(Species.name, Species.code).offset(offset).limit(limit)).all()
    return SpeciesListResponse(
        species=_read(db, rows), total=total or 0, limit=limit, offset=offset
    )


@router.post(
    "/species",
    response_model=SpeciesRead,
    status_code=status.HTTP_201_CREATED,
    responses={
        **refusal_responses(
            409,
            "The code, a name or an identifier is already in the catalogue",
            coded_refusal("species_code_taken", species=TEXT),
            *_TAKEN,
        ),
        **_INVALID,
    },
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def create_species(
    request: Request,
    species: SpeciesCreate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> SpeciesRead:
    """Add a species, an ingredient or a material to the catalogue."""
    audit = AuditContext.from_request(request, actor)
    fields = species.model_dump()
    parts = _parts(fields.pop("gives"))

    def stage(_deadline: float) -> SpeciesRead:
        row = Species(**fields, current_version=1)
        stage_species(db, row, parts, new=True)
        log_event(
            db,
            ctx=audit,
            action=AuditAction.CREATE,
            target_type=TargetType.SPECIES,
            target_id=row.code,
            after=snapshot(row, parts),
            strict=True,
        )
        db.refresh(row)
        return _read(db, [row])[0]

    return run_global_command(
        db,
        actor,
        handler=stage,
        audit_operation="species.create",
        serializer=lambda: lock_catalog(db, CATALOG_LOCK),
    )


@router.patch(
    "/species/{species_code}",
    response_model=SpeciesRead,
    responses={
        **_NOT_FOUND,
        **refusal_responses(
            409,
            "A name or an identifier belongs to another row, or another row needs the formula",
            *_TAKEN,
            coded_refusal("species_formula_in_use", species=TEXT, dependent=TEXT),
        ),
        **_INVALID,
    },
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_species(
    request: Request,
    species_code: str,
    update: SpeciesUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> SpeciesRead:
    """Edit one row; a ``gives`` list replaces every part the row gives."""
    audit = AuditContext.from_request(request, actor)
    changes = update.model_dump(exclude_unset=True)
    given = changes.pop("gives", None)

    def stage(_deadline: float) -> SpeciesRead:
        row = _species_or_404(db, species_code)
        parts_before = parts_of(db, row.code)
        before = snapshot(row, parts_before)
        parts = parts_before if given is None else _parts(given)
        for field, value in changes.items():
            setattr(row, field, value)
        if snapshot(row, parts) != before:
            stage_species(db, row, parts, new=False)
            stage_species_revision(db, row, actor, before)
            log_event(
                db,
                ctx=audit,
                action=AuditAction.UPDATE,
                target_type=TargetType.SPECIES,
                target_id=row.code,
                before=before,
                after=snapshot(row, parts),
                strict=True,
            )
            db.refresh(row)
        return _read(db, [row])[0]

    return run_global_command(
        db,
        actor,
        handler=stage,
        audit_operation="species.update",
        serializer=lambda: lock_catalog(db, CATALOG_LOCK),
    )
