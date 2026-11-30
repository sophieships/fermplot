"""Species catalogue writes and reads: the lock, the views the rules read, revisions and numbers.

The API and the seed check rows with ``species_rules.check_species``: the API against the
rows one write can meet, the seed against the whole catalogue, loaded once.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fastapi.encoders import jsonable_encoder
from sqlalchemy import ColumnElement, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.composition import Formula, degree_of_reduction, molar_mass, species_fraction
from app.models.domain import Species, SpeciesPart, SpeciesRevision
from app.services.audit_context import resolve_audit_actor_name
from app.services.command_receipts import advisory_lock_key
from app.services.species_rules import (
    CatalogView,
    Parts,
    accept,
    check_species,
    composition,
    fold,
    row_names,
)

SPECIES_NOT_FOUND = "species_not_found"
FIELDS = (
    "code",
    "name",
    "formula",
    "formula_kind",
    "charge",
    "ash_fraction",
    "carbon_fraction",
    "nitrogen_fraction",
    "fraction_source",
    "alternative_names",
    "inchikey",
    "pubchem_cid",
    "used_by_cells",
)
CATALOG_LOCK = advisory_lock_key("species_catalog")


@dataclass(frozen=True)
class PartNumbers:
    """One part a row gives, with the grams of it in one gram of the row."""

    species: str
    moles: float
    grams_per_gram: float


@dataclass(frozen=True)
class SpeciesNumbers:
    """What a row's formula gives on read: never stored."""

    molar_mass: float | None
    degree_of_reduction: float | None
    gives: tuple[PartNumbers, ...]


def parts_of(db: Session, code: str) -> Parts:
    """Return the parts a row gives, by part code."""
    rows = db.execute(
        select(SpeciesPart.gives_species, SpeciesPart.gives_moles)
        .where(SpeciesPart.species_code == code)
        .order_by(SpeciesPart.gives_species)
    ).all()
    return tuple((species, moles) for species, moles in rows)


def snapshot(row: Species, parts: Parts) -> dict[str, object]:
    """Serialize the row and its parts as a revision and the audit log record them."""
    state = {field: getattr(row, field) for field in FIELDS}
    state["gives"] = [{"species": species, "moles": moles} for species, moles in parts]
    return jsonable_encoder(state)


def name_matches(name: str) -> ColumnElement[bool]:
    """Return the condition that matches a row by its code, name or an alternative name.

    Both sides are case-folded in SQL, as the unique index on ``lower(name)`` is.
    """
    key = func.lower(name.strip())
    alternative = (
        func.jsonb_array_elements_text(Species.alternative_names)
        .table_valued("value")
        .alias("alternative_name")
    )
    return or_(
        Species.code == key,
        func.lower(Species.name) == key,
        exists(select(1).select_from(alternative).where(func.lower(alternative.c.value) == key)),
    )


def load_catalog(db: Session) -> CatalogView:
    """Read the whole catalogue, with every row's parts, into one view."""
    parts: dict[str, list[tuple[str, float]]] = {}
    for code, species, moles in db.execute(
        select(
            SpeciesPart.species_code, SpeciesPart.gives_species, SpeciesPart.gives_moles
        ).order_by(SpeciesPart.species_code, SpeciesPart.gives_species)
    ):
        parts.setdefault(code, []).append((species, moles))
    view = CatalogView()
    for row in db.scalars(select(Species)):
        accept(view, row, tuple(parts.get(row.code, ())))
    return view


def _write_view(db: Session, row: Species, parts: Parts, *, new: bool) -> CatalogView:
    view = CatalogView()
    others = select(Species.code).where(Species.code != row.code)
    for name in row_names(row):
        view.names.setdefault(fold(name), set()).update(
            db.scalars(others.where(name_matches(name)))
        )
    if row.inchikey is not None:
        view.inchikeys[row.inchikey] = set(
            db.scalars(others.where(Species.inchikey == row.inchikey))
        )
    if row.pubchem_cid is not None:
        view.pubchem_cids[row.pubchem_cid] = set(
            db.scalars(others.where(Species.pubchem_cid == row.pubchem_cid))
        )
    if new and (existing := db.get(Species, row.code)) is not None:
        view.rows[row.code] = existing
    needed = {species for species, _ in parts}
    if not new:
        for dependent in db.scalars(
            select(Species)
            .join(SpeciesPart, SpeciesPart.species_code == Species.code)
            .where(SpeciesPart.gives_species == row.code)
        ):
            view.rows[dependent.code] = dependent
            view.dependents.setdefault(row.code, set()).add(dependent.code)
            view.parts[dependent.code] = parts_of(db, dependent.code)
            needed.update(species for species, _ in view.parts[dependent.code])
    needed.discard(row.code)
    view.rows |= {
        part.code: part for part in db.scalars(select(Species).where(Species.code.in_(needed)))
    }
    return view


def stage_species(db: Session, row: Species, parts: Parts, *, new: bool) -> None:
    """Check the row a write would leave against the rows it can meet, then stage it.

    The row's parts are replaced by ``parts``.

    Raises:
        Refusal: ``422`` for a row the catalogue's rules refuse, ``409`` for a code, name,
            identifier or formula another row holds or needs.
    """
    with db.no_autoflush:
        view = _write_view(db, row, parts, new=new)
    check_species(view, row, parts, new=new)
    if new:
        db.add(row)
    db.flush()
    db.execute(delete(SpeciesPart).where(SpeciesPart.species_code == row.code))
    db.add_all(
        SpeciesPart(species_code=row.code, gives_species=species, gives_moles=moles)
        for species, moles in parts
    )
    db.flush()


def stage_species_revision(
    db: Session, row: Species, actor: object, before: dict[str, object]
) -> None:
    """Record the state before an edit at its version, and advance the row's version."""
    db.add(
        SpeciesRevision(
            species_code=row.code,
            version=row.current_version,
            changed_by=resolve_audit_actor_name(actor, context="species revision", strict=True),
            snapshot=before,
        )
    )
    row.current_version += 1
    db.flush()


def numbers(db: Session, rows: Sequence[Species]) -> dict[str, SpeciesNumbers]:
    """Compute each row's molar mass, degree of reduction and part fractions from formulas."""
    codes = [row.code for row in rows]
    parts: dict[str, list[tuple[str, float]]] = {code: [] for code in codes}
    for code, species, moles in db.execute(
        select(SpeciesPart.species_code, SpeciesPart.gives_species, SpeciesPart.gives_moles)
        .where(SpeciesPart.species_code.in_(codes))
        .order_by(SpeciesPart.species_code, SpeciesPart.gives_species)
    ):
        parts[code].append((species, moles))
    given = {species for listed in parts.values() for species, _ in listed}
    formulas: dict[str, Formula | None] = {row.code: composition(row) for row in rows}
    missing = given - formulas.keys()
    if missing:
        formulas |= {
            part.code: composition(part)
            for part in db.scalars(select(Species).where(Species.code.in_(missing)))
        }
    return {row.code: _numbers(formulas[row.code], parts[row.code], formulas) for row in rows}


def _numbers(
    formula: Formula | None,
    parts: Sequence[tuple[str, float]],
    formulas: Mapping[str, Formula | None],
) -> SpeciesNumbers:
    if formula is None:
        return SpeciesNumbers(None, None, ())
    gives = []
    for species, moles in parts:
        part = formulas[species]
        if part is None:
            raise ValueError(f"part {species} has no formula")
        gives.append(PartNumbers(species, moles, species_fraction(formula, part, moles)))
    return SpeciesNumbers(molar_mass(formula), degree_of_reduction(formula), tuple(gives))
