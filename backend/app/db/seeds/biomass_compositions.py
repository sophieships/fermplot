"""Read the citations and experimental basis of published biomass species."""

from pathlib import Path

from pydantic import ValidationError

from app.db.seeds.species_rows import seed_rows
from app.models.domain import Species
from app.schemas.species import SpeciesCitationRead
from app.services.csv_reader import read_csv_document
from app.services.species_rules import composition

SEED = Path(__file__).with_suffix(".csv")
_REQUIRED = (
    "species_code",
    "organism_code",
    "conditions",
    "elements_supported",
    "oxygen_basis",
    "ash_basis",
    "authors",
    "year",
    "title",
    "locator",
)


def _read_citation(raw: dict[str, str], line: int) -> SpeciesCitationRead:
    for column in _REQUIRED:
        value = raw.get(column, "")
        if not value.strip():
            raise ValueError(f"Row {line}: {column} is required, got {value!r}")
    doi, url = raw.get("doi", ""), raw.get("url", "")
    if not (doi.strip() or url.strip()):
        raise ValueError(f"Row {line}: doi or url is required, got {doi!r} and {url!r}")
    values = {
        column: raw[column] if raw.get(column, "").strip() else None
        for column in SpeciesCitationRead.model_fields
    }
    elements = [value.strip() for value in raw["elements_supported"].split(";")]
    try:
        return SpeciesCitationRead.model_validate({**values, "elements_supported": elements})
    except ValidationError as exc:
        error = exc.errors()[0]
        raise ValueError(
            f"Row {line}: {error['loc'][0]} {error['msg']}, got {error['input']!r}"
        ) from exc


def _check_species(citation: SpeciesCitationRead, species: Species, line: int) -> None:
    if "electrons" in citation.elements_supported:
        formula = composition(species)
        if formula is None or "O" not in formula.elements:
            raise ValueError(
                f"Row {line}: elements_supported requires a formula with oxygen for "
                f"{species.code!r}, got 'electrons'"
            )
    if (citation.ash_basis == "not given") != (species.ash_fraction is None):
        raise ValueError(
            f"Row {line}: ash_basis disagrees with ash_fraction {species.ash_fraction!r} "
            f"for {species.code!r}, got {citation.ash_basis!r}"
        )


def load_biomass_compositions(path: Path) -> dict[str, SpeciesCitationRead]:
    """Return citations by species code after validating the complete reference file."""
    document = read_csv_document(path.read_text(encoding="utf-8"))
    columns = document.normalized_columns
    species = {str(row.fields["code"]): row for row in seed_rows()}
    citations: dict[str, SpeciesCitationRead] = {}
    for line, cells in document.records:
        if len(cells) > len(columns):
            raise ValueError(f"Row {line}: unexpected columns, got {cells[len(columns) :]!r}")
        raw = dict(zip(columns, cells, strict=False))
        citation = _read_citation(raw, line)
        code = raw["species_code"]
        if code in citations:
            raise ValueError(f"Row {line}: duplicate species_code, got {code!r}")
        if code not in species:
            raise ValueError(f"Row {line}: species_code is absent from species.csv, got {code!r}")
        _check_species(citation, Species(**species[code].fields), line)
        citations[code] = citation
    return citations


BIOMASS_COMPOSITIONS = load_biomass_compositions(SEED)
