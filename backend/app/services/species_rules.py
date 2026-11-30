"""Species catalogue rules: what a row may hold, what it may be called and what its parts add up to.

The rules read a ``CatalogView``, the rows of the catalogue a write can meet. The API loads
the view one write needs; the seed loads the catalogue once and accepts each row it checks
into the view, so a later row meets it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from math import isclose

from app.core.composition import Formula, FormulaError, FormulaKind, read_formula, species_fraction
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Species

_BALANCE = 1e-9

type Parts = tuple[tuple[str, float], ...]


@dataclass
class CatalogView:
    """The catalogue rows a write can meet, indexed as the rules read them.

    Attributes:
        rows: Rows by code: each row a code, a part, a dependent or a dependent's part names.
        names: Codes of the rows that answer to each case-folded code, name or alternative name.
        inchikeys: Codes of the rows that hold each InChIKey.
        pubchem_cids: Codes of the rows that hold each PubChem identifier.
        dependents: Codes of the rows that give each code as a part.
        parts: Parts of each row in ``dependents``.
    """

    rows: dict[str, Species] = field(default_factory=dict)
    names: dict[str, set[str]] = field(default_factory=dict)
    inchikeys: dict[str, set[str]] = field(default_factory=dict)
    pubchem_cids: dict[int, set[str]] = field(default_factory=dict)
    dependents: dict[str, set[str]] = field(default_factory=dict)
    parts: dict[str, Parts] = field(default_factory=dict)
    _formulas: dict[str, Formula | None] = field(default_factory=dict)

    def formula(self, code: str) -> Formula | None:
        """Return the formula of a row in the view, read once."""
        if code not in self._formulas:
            self._formulas[code] = composition(self.rows[code])
        return self._formulas[code]


def fold(name: str) -> str:
    """Return the form a name is matched in: stripped and lower-case."""
    return name.strip().lower()


def row_names(row: Species) -> tuple[str, ...]:
    """Return every name a row answers to: its code, its name and its alternative names."""
    return (row.code, row.name, *row.alternative_names)


def accept(view: CatalogView, row: Species, parts: Parts) -> None:
    """Add a row to the view, so a later check meets its code, names, identifiers and parts."""
    view.rows[row.code] = row
    for name in row_names(row):
        view.names.setdefault(fold(name), set()).add(row.code)
    if row.inchikey is not None:
        view.inchikeys.setdefault(row.inchikey, set()).add(row.code)
    if row.pubchem_cid is not None:
        view.pubchem_cids.setdefault(row.pubchem_cid, set()).add(row.code)
    view.parts[row.code] = parts
    for species, _ in parts:
        view.dependents.setdefault(species, set()).add(row.code)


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


def check_species(view: CatalogView, row: Species, parts: Parts, *, new: bool) -> None:
    """Check the row a write would leave against the rows of the view.

    Raises:
        Refusal: ``422`` for a row the catalogue's rules refuse, ``409`` for a code, name,
            identifier or formula another row holds or needs.
    """
    _refuse_rules(row)
    formula = composition(row)
    if new and row.code in view.rows:
        raise Refusal(RefusalKind.CONFLICT, "species_code_taken", species=row.code)
    for name in row_names(row):
        if view.names.get(fold(name), set()) - {row.code}:
            raise Refusal(RefusalKind.CONFLICT, "species_name_taken", name=name)
    if row.inchikey is not None and view.inchikeys.get(row.inchikey, set()) - {row.code}:
        raise Refusal(RefusalKind.CONFLICT, "species_inchikey_taken", inchikey=row.inchikey)
    if row.pubchem_cid is not None and view.pubchem_cids.get(row.pubchem_cid, set()) - {row.code}:
        raise Refusal(
            RefusalKind.CONFLICT, "species_pubchem_cid_taken", pubchem_cid=row.pubchem_cid
        )
    _refuse_parts(view, row, formula, parts)
    if not new:
        _refuse_dependents(view, row, formula)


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


def _refuse_parts(view: CatalogView, row: Species, formula: Formula | None, parts: Parts) -> None:
    if not parts:
        return
    if row.code in (species for species, _ in parts):
        raise Refusal(RefusalKind.INVALID, "species_part_is_itself", part=row.code)
    if formula is None:
        raise Refusal(RefusalKind.INVALID, "species_parts_without_formula")
    given = []
    for species, moles in parts:
        if species not in view.rows:
            raise Refusal(RefusalKind.INVALID, "species_part_unknown", part=species)
        part = view.formula(species)
        if part is None:
            raise Refusal(RefusalKind.INVALID, "species_part_without_formula", part=species)
        try:
            species_fraction(formula, part, moles)
        except ValueError as error:
            raise Refusal(
                RefusalKind.INVALID,
                "species_part_exceeds_ingredient",
                part=species,
                message=str(error),
            ) from error
        given.append((part, moles))
    _refuse_unbalanced(row.code, formula, given)


def _refuse_dependents(view: CatalogView, row: Species, formula: Formula | None) -> None:
    for dependent in sorted(view.dependents.get(row.code, ())):
        in_use = Refusal(
            RefusalKind.CONFLICT, "species_formula_in_use", species=row.code, dependent=dependent
        )
        ingredient = view.formula(dependent)
        if ingredient is None or formula is None:
            raise in_use
        given = []
        for code, moles in view.parts[dependent]:
            part = formula if code == row.code else view.formula(code)
            if part is None or (code == row.code and not _fits(ingredient, part, moles)):
                raise in_use
            given.append((part, moles))
        _refuse_unbalanced(dependent, ingredient, given)


def _fits(ingredient: Formula, part: Formula, moles: float) -> bool:
    try:
        species_fraction(ingredient, part, moles)
    except ValueError:
        return False
    return True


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
