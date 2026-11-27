"""Species catalogue rules: what a row may hold, its parts, its revisions and its numbers.

The API and the seed both stage rows through ``stage_species``, so a seeded row passes
the same checks as one a platform admin writes.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import isclose

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.composition import (
    Formula,
    FormulaError,
    FormulaKind,
    degree_of_reduction,
    molar_mass,
    read_formula,
    species_fraction,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Species, SpeciesPart, SpeciesRevision
from app.services.audit_context import resolve_audit_actor_name
from app.services.command_receipts import advisory_lock_key

SPECIES_NOT_FOUND = "species_not_found"
FIELDS = (
    "code", "name", "formula", "formula_kind", "charge", "ash_fraction", "carbon_fraction",
    "nitrogen_fraction", "fraction_source", "alternative_names", "inchikey", "pubchem_cid",
    "used_by_cells",
)
_BALANCE = 1e-9
CATALOG_LOCK = advisory_lock_key("species_catalog")

type Parts = tuple[tuple[str, float], ...]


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


def composition(row: Species) -> Formula | None:
    """Read a row's formula with its stored kind, charge and ash fraction.

    Raises:
        Refusal: ``422 species_formula_invalid`` with the module's formula, token,
            position and reason.
    """
    if row.formula is None or row.formula_kind is None:
        return None
    try:
        return read_formula(
            row.formula,
            FormulaKind(row.formula_kind),
            charge=row.charge,
            ash_fraction=row.ash_fraction or 0.0,
        )
    except FormulaError as error:
        raise Refusal(
            RefusalKind.INVALID,
            "species_formula_invalid",
            formula=row.formula,
            token=error.context["token"],
            position=error.context["position"],
            reason=error.context["reason"],
        ) from error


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


def name_matches(name: str):
    """Return the condition that matches a row by its code, name or an alternative name.

    Both sides are case-folded in SQL, as the unique index on ``lower(name)`` is.
    """
    key = func.lower(name.strip())
    alternative = func.jsonb_array_elements_text(Species.alternative_names).table_valued(
        "value"
    ).alias("alternative_name")
    return or_(
        Species.code == key,
        func.lower(Species.name) == key,
        exists(select(1).select_from(alternative).where(func.lower(alternative.c.value) == key)),
    )


def _refuse_rules(row: Species) -> None:
    if row.ash_fraction is not None and row.formula_kind != FormulaKind.EMPIRICAL:
        raise Refusal(RefusalKind.INVALID, "species_ash_fraction_not_allowed")
    fractions = row.carbon_fraction is not None or row.nitrogen_fraction is not None
    if row.formula is not None and fractions:
        raise Refusal(RefusalKind.INVALID, "species_formula_with_fractions")
    if fractions != (row.fraction_source is not None):
        raise Refusal(RefusalKind.INVALID, "species_fraction_source_mismatch")
    if (row.carbon_fraction or 0) + (row.nitrogen_fraction or 0) > 1:
        raise Refusal(RefusalKind.INVALID, "species_fractions_above_one")
    if row.formula is None and row.charge != 0:
        raise Refusal(RefusalKind.INVALID, "species_charge_without_formula")


def _refuse_names(db: Session, row: Species) -> None:
    others = select(Species.code).where(Species.code != row.code)
    for name in (row.code, row.name, *row.alternative_names):
        if db.scalar(others.where(name_matches(name)).limit(1)) is not None:
            raise Refusal(RefusalKind.CONFLICT, "species_name_taken", name=name)


def _refuse_identifiers(db: Session, row: Species) -> None:
    others = select(Species.code).where(Species.code != row.code)
    if row.inchikey is not None and db.scalar(others.where(Species.inchikey == row.inchikey)):
        raise Refusal(RefusalKind.CONFLICT, "species_inchikey_taken", inchikey=row.inchikey)
    if row.pubchem_cid is not None and db.scalar(
        others.where(Species.pubchem_cid == row.pubchem_cid)
    ):
        raise Refusal(
            RefusalKind.CONFLICT, "species_pubchem_cid_taken", pubchem_cid=row.pubchem_cid
        )


def _part_formula(ingredient: Formula, part: Species, moles: float) -> Formula:
    given = composition(part)
    if given is None:
        raise Refusal(RefusalKind.INVALID, "species_part_without_formula", part=part.code)
    try:
        species_fraction(ingredient, given, moles)
    except ValueError as error:
        raise Refusal(
            RefusalKind.INVALID, "species_part_exceeds_ingredient", part=part.code,
            message=str(error),
        ) from error
    return given


def _refuse_unbalanced(code: str, whole: Formula, parts: Sequence[tuple[Formula, float]]) -> None:
    elements = set(whole.elements).union(*(part.elements for part, _ in parts))
    for element in sorted(elements):
        given = sum(moles * part.elements.get(element, 0) for part, moles in parts)
        if not isclose(whole.elements.get(element, 0), given, rel_tol=_BALANCE, abs_tol=_BALANCE):
            raise Refusal(
                RefusalKind.INVALID, "species_parts_unbalanced", species=code, element=element
            )
    charge = sum(moles * part.charge for part, moles in parts)
    if not isclose(whole.charge, charge, rel_tol=_BALANCE, abs_tol=_BALANCE):
        raise Refusal(
            RefusalKind.INVALID, "species_parts_unbalanced", species=code, element="charge"
        )


def _refuse_parts(db: Session, row: Species, formula: Formula | None, parts: Parts) -> None:
    if not parts:
        return
    codes = [species for species, _ in parts]
    if row.code in codes:
        raise Refusal(RefusalKind.INVALID, "species_part_is_itself", part=row.code)
    if formula is None:
        raise Refusal(RefusalKind.INVALID, "species_parts_without_formula")
    found = {part.code: part for part in db.scalars(select(Species).where(Species.code.in_(codes)))}
    given = []
    for species, moles in parts:
        part = found.get(species)
        if part is None:
            raise Refusal(RefusalKind.INVALID, "species_part_unknown", part=species)
        given.append((_part_formula(formula, part, moles), moles))
    _refuse_unbalanced(row.code, formula, given)


def _refuse_dependents(db: Session, row: Species, formula: Formula | None) -> None:
    dependents = db.scalars(
        select(Species)
        .join(SpeciesPart, SpeciesPart.species_code == Species.code)
        .where(SpeciesPart.gives_species == row.code)
        .order_by(Species.code)
    ).all()
    for dependent in dependents:
        ingredient = composition(dependent)
        if ingredient is None or formula is None:
            raise Refusal(
                RefusalKind.CONFLICT, "species_formula_in_use",
                species=row.code, dependent=dependent.code,
            )
        parts = parts_of(db, dependent.code)
        others = _formulas(
            db.scalars(select(Species).where(Species.code.in_([code for code, _ in parts])))
        )
        given = []
        for code, moles in parts:
            part = formula if code == row.code else others[code]
            if part is None or (code == row.code and not _fits(ingredient, part, moles)):
                raise Refusal(
                    RefusalKind.CONFLICT, "species_formula_in_use",
                    species=row.code, dependent=dependent.code,
                )
            given.append((part, moles))
        _refuse_unbalanced(dependent.code, ingredient, given)


def _fits(ingredient: Formula, part: Formula, moles: float) -> bool:
    try:
        species_fraction(ingredient, part, moles)
    except ValueError:
        return False
    return True


def stage_species(db: Session, row: Species, parts: Parts, *, new: bool) -> None:
    """Check the row a write would leave, then stage it and replace its parts.

    Raises:
        Refusal: ``422`` for a row the catalogue's rules refuse, ``409`` for a code, name,
            identifier or formula another row holds or needs.
    """
    _refuse_rules(row)
    formula = composition(row)
    with db.no_autoflush:
        if new and db.get(Species, row.code) is not None:
            raise Refusal(RefusalKind.CONFLICT, "species_code_taken", species=row.code)
        _refuse_names(db, row)
        _refuse_identifiers(db, row)
        _refuse_parts(db, row, formula, parts)
        if not new:
            _refuse_dependents(db, row, formula)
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
        formulas |= _formulas(db.scalars(select(Species).where(Species.code.in_(missing))))
    return {
        row.code: _numbers(formulas[row.code], parts[row.code], formulas) for row in rows
    }


def _formulas(rows: Iterable[Species]) -> dict[str, Formula | None]:
    return {row.code: composition(row) for row in rows}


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
