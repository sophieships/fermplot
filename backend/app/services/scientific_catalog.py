"""Stable identity for mutable catalog inputs to scientific representations."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import TypedDict, get_args
from uuid import UUID

from sqlalchemy import ColumnElement, RowMapping, func, select
from sqlalchemy.orm import Session, attributes

from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.core.measurement_category import MeasurementCategoryType
from app.core.quantity_kinds import CELL_DENSITY_ROOT, GAS_FLOW_KINDS
from app.db.scientific_read import ScientificReadSession
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    MeasurementChannel,
    MeasurementType,
    ScientificCatalogEpoch,
    Species,
    Unit,
    Workspace,
)
from app.schemas.balance_roles import MetricIdentity, UnitCheck
from app.schemas.scientific_specs import TiterBasis
from app.services.pilot_plan_selection import active_plan
from app.services.response_spec_versions import count_harvest_titer_responses
from app.services.scientific_eligibility import UnitFingerprints
from app.services.species_conversion import (
    MOLAR_ROOTS,
    Formulas,
    SpeciesBasisMissing,
    load_species_rows,
    paired_root,
    species_basis,
)
from app.services.species_rules import composition
from app.services.unit_conversion import conversion_root, units_share_dimension
from app.services.unit_resolution import load_unit_resolver

_METRIC_FIELDS = (
    "id",
    "code",
    "default_unit_id",
    "data_type",
    "method",
    "basis",
    "wavelength",
    "assay_type",
)
_UNIT_FIELDS = (
    "id",
    "symbol",
    "unit_type",
    "conversion_factor_numerator",
    "conversion_factor_denominator",
    "conversion_offset_numerator",
    "conversion_offset_denominator",
    "base_unit_id",
)

_FINGERPRINT = MeasurementChannel.unit_evidence["catalogue_fingerprint"].astext
METRIC_ROLE_IN_USE = "metric_role_in_use"


class _UnitTreeRow(TypedDict):
    id: UUID
    symbol: str
    unit_type: str
    conversion_factor_numerator: int | None
    conversion_factor_denominator: int | None
    conversion_offset_numerator: int | None
    conversion_offset_denominator: int | None
    base_unit_id: UUID | None


class _MetricDefinition(TypedDict):
    code: str
    measurement_category: MeasurementCategoryType | None
    analysis_role: str | None


def harvest_titer_metric() -> ColumnElement[bool]:
    return (
        (MeasurementType.analysis_role == "product")
        & MeasurementType.quantity_kind.in_(get_args(TiterBasis))
    ).is_(True)


def require_unused_harvest_titer_metric(db: Session, metric_id: UUID) -> None:
    """Take FOR NO KEY UPDATE on the metric before counting harvest-titer responses.

    Ensures concurrent authoring finishes before a role or quantity kind change is checked.

    Raises:
        Refusal: ``metric_role_in_use`` (409) when stored harvest titer responses use it.
    """
    db.execute(
        select(MeasurementType.id)
        .where(MeasurementType.id == metric_id)
        .with_for_update(key_share=True)
    )
    if response_count := count_harvest_titer_responses(db, metric_id):
        raise Refusal(
            RefusalKind.CONFLICT,
            METRIC_ROLE_IN_USE,
            message=(
                f"Stored harvest titer responses using this metric ({response_count}) "
                "require its current quantity kind and product role."
            ),
            response_count=response_count,
        )


def metric_identity(db: Session, metric: MeasurementType) -> MetricIdentity:
    unit = db.get(Unit, metric.default_unit_id) if metric.default_unit_id else None
    root = conversion_root(unit).symbol if unit is not None else None
    return MetricIdentity(
        metric.quantity_kind,
        metric.species,
        molar=root in MOLAR_ROOTS,
        canonical_symbol=root if unit is None or root == CELL_DENSITY_ROOT else unit.symbol,
    )


def gas_fraction_factor(source: Unit, target: Unit) -> Fraction | None:
    """Return the factor from the source unit's % or 1 root to mol/mol.

    Returns None if no bridge applies.
    """
    if target.symbol != "mol/mol":
        return None
    return {"%": Fraction(1, 100), "1": Fraction(1)}.get(conversion_root(source).symbol)


def balance_unit_check(db: Session, metrics: Mapping[UUID, MeasurementType]) -> UnitCheck:
    units = load_unit_resolver(db)

    def convertible(metric_id: UUID, target_symbol: str) -> bool:
        source = units.binding_by_id(metrics[metric_id].default_unit_id)
        target = units.resolve(target_symbol).unit
        return (
            source is not None
            and target is not None
            and (
                units_share_dimension(source, target)
                or gas_fraction_factor(source, target) is not None
            )
        )

    return convertible


class CatalogueEpochChanged(Refusal, RuntimeError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            RefusalKind.BUSY,
            "scientific_catalogue_changed",
            text=message,
            headers={"Retry-After": "1"},
        )


def read_catalog_epoch(db: Session) -> int:
    """Read the catalog epoch without locking; call before resolving catalog inputs."""
    with db.no_autoflush:
        return db.execute(
            select(ScientificCatalogEpoch.revision).where(ScientificCatalogEpoch.id == 1)
        ).scalar_one()


def locked_catalog_epoch(db: Session) -> int:
    """Read the catalog epoch under ``FOR SHARE`` held until transaction end.

    Must be called after all domain locks and catalog reads; acquire no catalog-record
    locks after this fence.
    """
    with db.no_autoflush:
        return db.execute(
            select(ScientificCatalogEpoch.revision)
            .where(ScientificCatalogEpoch.id == 1)
            .with_for_update(read=True)
        ).scalar_one()


def fence_catalog_epoch(db: Session, expected: int) -> None:
    """Take ``FOR SHARE`` on the catalog epoch and raise ``CatalogueEpochChanged`` on drift.

    Must be the final fence after all domain locks and catalog reads; acquire no
    catalog-record locks after it.
    """
    with db.no_autoflush:
        current = db.execute(
            select(ScientificCatalogEpoch.revision)
            .where(ScientificCatalogEpoch.id == 1)
            .with_for_update(read=True)
        ).scalar_one()
    if current != expected:
        raise CatalogueEpochChanged("Scientific catalog changed; retry the command.")


def scientific_catalog_fingerprint(db: Session) -> str:
    """Hash all MeasurementType, Unit, and Species rows in the caller's snapshot."""
    catalog = {}
    for model in (MeasurementType, Unit, Species):
        table = model.__table__
        rows = db.execute(select(table).order_by(*table.primary_key.columns)).mappings().all()
        catalog[table.name] = [dict(row) for row in rows]
    return canonical_digest(catalog, ASCII_COMPACT_STR)


def run_data_catalog_fingerprint(
    db: Session, *, catalog_rows_fingerprint: str | None = None
) -> str:
    """Hash catalog rows plus the active plan registration ID when one is active."""
    catalogue = catalog_rows_fingerprint or scientific_catalog_fingerprint(db)
    plan = active_plan(db)
    if plan is None:
        return catalogue
    return canonical_digest(
        {"catalog": catalogue, "active_plan_registration_id": str(plan.registration.id)},
        ASCII_COMPACT_STR,
    )


def adopted_units(db: Session) -> dict[str, str]:
    """Map each metric whose absent unit the active plan adopts to its canonical unit."""
    plan = active_plan(db)
    if plan is None:
        return {}
    return {
        approval["metric_id"]: approval["canonical_unit_id"]
        for approval in plan.registration.plan["metrics"]
        if approval["absent_unit"] == "adopt_canonical"
    }


def _conversion_trees(db: Session) -> dict[UUID, list[_UnitTreeRow]]:
    rows = [
        _UnitTreeRow(
            id=row["id"],
            symbol=row["symbol"],
            unit_type=row["unit_type"],
            conversion_factor_numerator=row["conversion_factor_numerator"],
            conversion_factor_denominator=row["conversion_factor_denominator"],
            conversion_offset_numerator=row["conversion_offset_numerator"],
            conversion_offset_denominator=row["conversion_offset_denominator"],
            base_unit_id=row["base_unit_id"],
        )
        for row in db.execute(
            select(*(Unit.__table__.c[field] for field in _UNIT_FIELDS)).order_by(Unit.id)
        )
        .mappings()
        .all()
    ]
    units = {row["id"]: Unit(**row) for row in rows}
    for unit in units.values():
        attributes.set_committed_value(unit, "base_unit", units.get(unit.base_unit_id))
    roots = {unit.id: conversion_root(unit).id for unit in units.values()}
    trees = defaultdict(list)
    for row in rows:
        trees[roots[row["id"]]].append(row)
    return {unit_id: trees[root] for unit_id, root in roots.items()}


def _root_symbol(tree: list[_UnitTreeRow]) -> str:
    return next(row["symbol"] for row in tree if row["base_unit_id"] is None)


def _tree_digests(trees: dict[UUID, list[_UnitTreeRow]]) -> dict[str, str]:
    digests: dict[UUID, str] = {}
    for tree in trees.values():
        key = tree[0]["id"]
        if key not in digests:
            digests[key] = canonical_digest({"units": tree}, ASCII_COMPACT_STR)
    return {str(unit_id): digests[tree[0]["id"]] for unit_id, tree in trees.items()}


def unit_tree_fingerprints(db: Session) -> dict[str, str]:
    return _tree_digests(_conversion_trees(db))


def metric_row_fingerprints(db: Session) -> dict[str, str]:
    table = MeasurementType.__table__
    rows = db.execute(select(table).order_by(table.c.id)).mappings()
    return {str(row["id"]): canonical_digest(dict(row), ASCII_COMPACT_STR) for row in rows}


def _through_species(
    metric: dict[str, object],
    row: RowMapping,
    units: list[_UnitTreeRow],
    paired_units: list[_UnitTreeRow],
    formulas: Formulas,
    species_rows: dict[str, Species],
) -> str | None:
    try:
        basis = species_basis(row["species"], row["reported_as"], formulas)
    except SpeciesBasisMissing:
        return None
    definitions = {}
    for code in (row["species"], basis.species):
        species = species_rows[code]
        definitions[code] = {
            "formula": species.formula,
            "formula_kind": species.formula_kind,
            "charge": species.charge,
            "ash_fraction": species.ash_fraction,
        }
    return canonical_digest(
        {
            "measurement_types": [metric],
            "units": units,
            "paired_units": paired_units,
            "metric_species": row["species"],
            "reported_as": row["reported_as"],
            "species": basis.species,
            "molar_mass": basis.molar_mass,
            "definitions": definitions,
        },
        ASCII_COMPACT_STR,
    )


def _species_formulas(
    db: Session, metric_species: Iterable[tuple[str | None, str | None]]
) -> tuple[dict[str, Species], Formulas]:
    rows = load_species_rows(
        db, {code for pair in metric_species for code in pair if code is not None}
    )
    return rows, {code: composition(row) for code, row in rows.items()}


def metric_species_formulas(db: Session, metrics: Iterable[MeasurementType]) -> Formulas:
    return _species_formulas(db, [(metric.species, metric.reported_as) for metric in metrics])[1]


def unit_evidence_fingerprints(db: Session) -> UnitFingerprints:
    """Compute unit-evidence fingerprints for every metric and its conversion tree.

    Includes gas-flow roles, active-plan canonical-unit adoptions, and species-conversion
    fingerprints covering paired unit trees, species definitions, and molar masses.
    A scientific read snapshot computes them once; any other session reads them afresh.
    """
    if isinstance(db, ScientificReadSession):
        return db.once_per_snapshot(_read_unit_evidence_fingerprints)
    return _read_unit_evidence_fingerprints(db)


def _read_unit_evidence_fingerprints(db: Session) -> UnitFingerprints:
    metric_rows = (
        db.execute(
            select(
                *(MeasurementType.__table__.c[field] for field in _METRIC_FIELDS),
                MeasurementType.species,
                MeasurementType.reported_as,
                MeasurementType.quantity_kind,
            ).order_by(MeasurementType.id)
        )
        .mappings()
        .all()
    )
    trees = _conversion_trees(db)
    by_root = {_root_symbol(tree): tree for tree in trees.values()}
    fingerprints, pairing = {}, {}
    for row in metric_rows:
        metric = {field: row[field] for field in _METRIC_FIELDS}
        unit_id = metric["default_unit_id"]
        units = trees[unit_id] if unit_id is not None else []
        fingerprints[str(metric["id"])] = canonical_digest(
            {"measurement_types": [metric], "units": units}, ASCII_COMPACT_STR
        )
        paired = None if unit_id is None else by_root.get(paired_root(_root_symbol(units)))
        if paired is not None:
            pairing[str(metric["id"])] = (metric, row, units, paired)
    species_rows, formulas = _species_formulas(
        db, [(row["species"], row["reported_as"]) for _, row, _, _ in pairing.values()]
    )
    through_species = {}
    for metric_id, (metric, row, units, paired) in pairing.items():
        digest = _through_species(metric, row, units, paired, formulas, species_rows)
        if digest is not None:
            through_species[metric_id] = digest
    return UnitFingerprints(
        fingerprints,
        adopt_canonical=adopted_units(db),
        unit_trees=_tree_digests(trees),
        reported_kinds={
            str(row["id"]): row["quantity_kind"]
            for row in metric_rows
            if row["default_unit_id"] is None and row["quantity_kind"] is not None
        },
        through_species=through_species,
        formulas=formulas,
        gas_flow_metric_ids={
            str(row["id"]): row["quantity_kind"]
            for row in metric_rows
            if row["quantity_kind"] in GAS_FLOW_KINDS
        },
    )


def stale_evidence_condition(unit_fingerprints: dict[str, str]) -> ColumnElement[bool]:
    return _FINGERPRINT.is_not(None) & _FINGERPRINT.not_in(sorted(set(unit_fingerprints.values())))


def stale_observation_count(db: Session) -> int:
    """Count stored points with stale unit evidence across non-archived workspaces."""
    return db.execute(
        select(func.coalesce(func.sum(MeasurementChannel.point_count), 0))
        .join(Workspace, Workspace.id == MeasurementChannel.workspace_id)
        .where(
            stale_evidence_condition(unit_evidence_fingerprints(db)),
            Workspace.status != "archived",
        ),
    ).scalar_one()


def workspace_has_stale_catalogue(db: Session, workspace_id: UUID) -> bool:
    return db.execute(
        select(
            select(MeasurementChannel.id)
            .where(
                MeasurementChannel.workspace_id == workspace_id,
                stale_evidence_condition(unit_evidence_fingerprints(db)),
            )
            .exists()
        )
    ).scalar_one()


def scientific_metric_definitions(db: Session) -> list[_MetricDefinition]:
    rows = (
        db.execute(
            select(
                MeasurementType.code,
                MeasurementType.measurement_category,
                MeasurementType.analysis_role,
            ).order_by(MeasurementType.code)
        )
        .mappings()
        .all()
    )
    return [
        _MetricDefinition(
            code=row["code"],
            measurement_category=row["measurement_category"],
            analysis_role=row["analysis_role"],
        )
        for row in rows
    ]
