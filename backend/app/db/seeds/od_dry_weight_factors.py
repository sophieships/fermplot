"""Read published factors, each with its citation and locator, checked against the source."""

from pathlib import Path

from app.core.numeric_cells import read_cell
from app.schemas.od_dry_weight_factors import DryWeightFactorRead
from app.services.csv_reader import read_csv_document

SEED = Path(__file__).with_suffix(".csv")
_MIN = "factor_min_g_per_l_per_od"
_MAX = "factor_max_g_per_l_per_od"


class DryWeightFactorRow(DryWeightFactorRead):
    """The catalog identity and original printed values of a reference row."""

    organism_code: str
    value_as_printed: str | None
    unit_as_printed: str | None


def _positive_factor(row: dict[str, str], line: int, column: str) -> float:
    raw = row.get(column, "")
    _, value = read_cell(raw)
    if value is None or value <= 0:
        raise ValueError(f"Row {line}: {column} must be positive and finite, got {raw!r}")
    return value


def load_dry_weight_factors(path: Path) -> tuple[DryWeightFactorRow, ...]:
    """Return every reference row after validating the complete file."""
    document = read_csv_document(path.read_text(encoding="utf-8"))
    columns = document.normalized_columns
    factors: list[DryWeightFactorRow] = []
    seen: dict[tuple[str, str, str, str, str | None, str | None], int] = {}
    for line, cells in document.records:
        if len(cells) > len(columns):
            raise ValueError(f"Row {line}: unexpected columns, got {cells[len(columns) :]!r}")
        raw = dict(zip(columns, cells, strict=False))
        for column in ("authors", "year", "title", "locator"):
            value = raw.get(column, "")
            if not value.strip():
                raise ValueError(f"Row {line}: {column} is required, got {value!r}")
        doi, url = raw.get("doi", ""), raw.get("url", "")
        if not (doi.strip() or url.strip()):
            raise ValueError(f"Row {line}: doi or url is required, got {doi!r} and {url!r}")
        minimum = _positive_factor(raw, line, _MIN)
        maximum = _positive_factor(raw, line, _MAX)
        if maximum < minimum:
            raise ValueError(f"Row {line}: {_MAX} is below {_MIN}, got {raw[_MAX]!r}")

        values = {column: raw.get(column) or None for column in DryWeightFactorRow.model_fields}
        row = DryWeightFactorRow.model_validate({**values, _MIN: minimum, _MAX: maximum})
        for column, value in (("doi", doi.strip().casefold()), ("url", url.strip())):
            if value:
                key = (row.organism_code, column, value, row.locator, row.strain, row.instrument)
                if key in seen:
                    raise ValueError(
                        f"Row {line}: duplicate {column} {raw[column]!r} at locator "
                        f"{row.locator!r} for this organism, strain and instrument "
                        f"(row {seen[key]})"
                    )
                seen[key] = line
        factors.append(row)
    return tuple(factors)


DRY_WEIGHT_FACTORS = load_dry_weight_factors(SEED)
