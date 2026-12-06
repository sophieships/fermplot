"""Read the seeded species catalogue from CSV."""

import csv
from dataclasses import dataclass
from pathlib import Path

SEED = Path(__file__).with_name("species.csv")


@dataclass(frozen=True)
class SeedRow:
    """One row of the seed file: the row's fields and its parts."""

    fields: dict[str, object]
    parts: tuple[tuple[str, float], ...]


def _number(text: str) -> float | None:
    return float(text) if text else None


def _parts(row: dict[str, str]) -> tuple[tuple[str, float], ...]:
    if not row["gives_species"]:
        return ()
    species = row["gives_species"].split("|")
    moles = [float(value) for value in row["gives_moles"].split("|")]
    if len(species) != len(moles):
        raise ValueError(f"{row['code']}: {len(species)} parts and {len(moles)} mole counts")
    return tuple(sorted(zip(species, moles, strict=True)))


def seed_rows(path: Path = SEED) -> list[SeedRow]:
    """Read the seed file.

    Raises:
        ValueError: If a row's parts and mole counts differ in number.
    """
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return [
        SeedRow(
            fields={
                "code": row["code"],
                "name": row["name"],
                "formula": row["formula"] or None,
                "formula_kind": row["formula_kind"] or None,
                "charge": int(row["charge"]),
                "ash_fraction": _number(row["ash_fraction"]),
                "carbon_fraction": _number(row["carbon_fraction"]),
                "nitrogen_fraction": _number(row["nitrogen_fraction"]),
                "fraction_source": row["fraction_source"] or None,
                "alternative_names": [name for name in row["alternative_names"].split("|") if name],
                "inchikey": row["inchikey"] or None,
                "pubchem_cid": int(row["pubchem_cid"]) if row["pubchem_cid"] else None,
                "used_by_cells": row["used_by_cells"],
            },
            parts=_parts(row),
        )
        for row in rows
    ]
