"""The seeded species catalogue: ``species.csv``, inserted where a code is missing.

A row is staged through the catalogue's own checks, under the lock the API's writes take.
A row the checks refuse, such as one whose name an admin has already given another row,
fails the command after every refusal is printed; every existing row is left unchanged.
A seeded row writes no audit row or revision, as a seeded metric does not.
"""

import csv
from dataclasses import dataclass
from pathlib import Path

import click
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal
from app.models.domain import Species
from app.services.platform_commands import lock_catalog
from app.services.species import CATALOG_LOCK, Parts, stage_species

SEED = Path(__file__).with_name("species.csv")


@dataclass(frozen=True)
class SeedRow:
    """One row of the seed file: the row's fields, its parts and the record's molar mass."""

    fields: dict[str, object]
    parts: Parts
    record_molar_mass: str | None


def _number(text: str) -> float | None:
    return float(text) if text else None


def _parts(row: dict[str, str]) -> Parts:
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
                "alternative_names": [
                    name for name in row["alternative_names"].split("|") if name
                ],
                "inchikey": row["inchikey"] or None,
                "pubchem_cid": int(row["pubchem_cid"]) if row["pubchem_cid"] else None,
                "used_by_cells": row["used_by_cells"],
            },
            parts=_parts(row),
            record_molar_mass=row["record_molar_mass"] or None,
        )
        for row in rows
    ]


class SeedRefused(Exception):
    """One or more seeded rows were refused by the catalogue's checks."""


def seed_species(db: Session, dry_run: bool = False) -> None:
    """Insert each seeded row whose code is missing, after the rows it gives.

    Every refusal is printed before the command fails, so one run names them all.

    Raises:
        ValueError: If a missing row gives a part that neither the catalogue nor the seed
            holds.
        SeedRefused: If the catalogue's checks refused any row.
    """
    lock_catalog(db, CATALOG_LOCK)
    present = set(db.scalars(select(Species.code)))
    kept = len(present)
    pending = [row for row in seed_rows(SEED) if row.fields["code"] not in present]
    created = refused = 0
    while pending:
        ready = [row for row in pending if all(part in present for part, _ in row.parts)]
        if not ready:
            codes = ", ".join(str(row.fields["code"]) for row in pending)
            raise ValueError(f"seeded species give parts no row holds: {codes}")
        for row in ready:
            code = str(row.fields["code"])
            present.add(code)
            if dry_run:
                click.echo(f"  [CREATE] species {code}")
                created += 1
                continue
            try:
                stage_species(db, Species(**row.fields, current_version=1), row.parts, new=True)
            except Refusal as refusal:
                click.echo(f"  [REFUSED] species {code}: {refusal.detail}", err=True)
                refused += 1
                continue
            click.echo(f"  [CREATE] species {code}")
            created += 1
        pending = [row for row in pending if row not in ready]
    click.echo(f"Species: {created} created, {refused} refused, {kept} already present")
    if refused:
        raise SeedRefused(f"{refused} seeded species refused")
