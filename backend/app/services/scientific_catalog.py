"""Stable identity for mutable catalog inputs to scientific representations."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, attributes

from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    ActivePilotCataloguePlan,
    MeasurementChannel,
    MeasurementType,
    PilotCatalogueRegistration,
    ScientificCatalogEpoch,
    Unit,
    Workspace,
)
from app.schemas.catalogue_readiness import PLAN_SCHEMA_VERSION
from app.services.scientific_eligibility import UnitFingerprints
from app.services.unit_conversion import conversion_root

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


class CatalogueEpochChanged(Refusal, RuntimeError):
    """The catalogue changed while scientific publication inputs were assembled."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            RefusalKind.BUSY,
            "scientific_catalogue_changed",
            text=message,
            headers={"Retry-After": "1"},
        )


def read_catalog_epoch(db: Session) -> int:
    """Read before resolving any catalogue inputs, without taking a catalogue lock."""
    with db.no_autoflush:
        return db.execute(
            select(ScientificCatalogEpoch.revision).where(ScientificCatalogEpoch.id == 1)
        ).scalar_one()


def locked_catalog_epoch(db: Session) -> int:
    """Read the epoch under a share lock held until the caller commits or rolls back.

    Take this after every domain lock and catalogue read, the way ``fence_catalog_epoch``
    is taken: it is the final fence, and no catalogue-record lock may follow it.
    """
    with db.no_autoflush:
        return db.execute(
            select(ScientificCatalogEpoch.revision)
            .where(ScientificCatalogEpoch.id == 1)
            .with_for_update(read=True)
        ).scalar_one()


def fence_catalog_epoch(db: Session, expected: int) -> None:
    """Lock the epoch after all domain/catalogue reads and reject a changed catalogue.

    The shared lock remains until the caller commits or rolls back. Callers must acquire
    domain locks and read every catalogue definition before this final fence, then retain
    it through publication. No catalogue-record locks may be acquired after the fence.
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
    """Hash catalog rows from the caller's scientific read snapshot."""
    catalog = {}
    for model in (MeasurementType, Unit):
        table = model.__table__
        rows = db.execute(select(table).order_by(table.c.id)).mappings().all()
        catalog[table.name] = [dict(row) for row in rows]
    return canonical_digest(catalog, ASCII_COMPACT_STR)


def _adopting_metrics(db: Session) -> dict[str, str]:
    plan = db.execute(
        select(PilotCatalogueRegistration.plan)
        .join(
            ActivePilotCataloguePlan,
            ActivePilotCataloguePlan.registration_id == PilotCatalogueRegistration.id,
        )
        .where(ActivePilotCataloguePlan.id == 1)
    ).scalar_one_or_none()
    if plan is None or plan.get("schema_version") != PLAN_SCHEMA_VERSION:
        return {}
    return {
        approval["metric_id"]: approval["canonical_unit_id"]
        for approval in plan["metrics"]
        if approval["absent_unit"] == "adopt_canonical"
    }


def _conversion_trees(db: Session) -> dict[UUID, list[dict]]:
    """Map each unit's id to the rows of every unit that shares its conversion root."""
    rows = [
        dict(row)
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


def unit_tree_fingerprints(db: Session) -> dict[str, str]:
    """Hash each unit's conversion tree: every unit it converts to or from, as stored."""
    return {
        str(unit_id): canonical_digest({"units": tree}, ASCII_COMPACT_STR)
        for unit_id, tree in _conversion_trees(db).items()
    }


def metric_row_fingerprints(db: Session) -> dict[str, str]:
    """Hash each metric's row as stored, every column of it."""
    table = MeasurementType.__table__
    rows = db.execute(select(table).order_by(table.c.id)).mappings()
    return {str(row["id"]): canonical_digest(dict(row), ASCII_COMPACT_STR) for row in rows}


def unit_evidence_fingerprints(db: Session) -> UnitFingerprints:
    """Return unit fingerprints with current gas-flow roles and canonical-unit adoptions."""
    metric_rows = (
        db.execute(
            select(*(MeasurementType.__table__.c[field] for field in _METRIC_FIELDS)).order_by(
                MeasurementType.id
            )
        )
        .mappings()
        .all()
    )
    trees = _conversion_trees(db)
    fingerprints = {
        str(metric["id"]): canonical_digest(
            {
                "measurement_types": [dict(metric)],
                "units": trees[metric["default_unit_id"]]
                if metric["default_unit_id"] is not None
                else [],
            },
            ASCII_COMPACT_STR,
        )
        for metric in metric_rows
    }
    gas_metrics = db.execute(
        select(MeasurementType.id, MeasurementType.quantity_kind).where(
            MeasurementType.quantity_kind.in_(GAS_FLOW_KINDS)
        )
    )
    return UnitFingerprints(
        fingerprints,
        adopt_canonical=_adopting_metrics(db),
        gas_flow_metric_ids={str(metric_id): role for metric_id, role in gas_metrics if role},
    )


def stale_evidence_condition(unit_fingerprints: dict[str, str]) -> ColumnElement[bool]:
    """Match channel rows whose unit evidence records a fingerprint no metric has now."""
    return _FINGERPRINT.is_not(None) & _FINGERPRINT.not_in(sorted(set(unit_fingerprints.values())))


def stale_observation_count(db: Session) -> int:
    """Count stored points with stale unit evidence in workspaces that are not archived."""
    return db.execute(
        select(func.coalesce(func.sum(MeasurementChannel.point_count), 0))
        .join(Workspace, Workspace.id == MeasurementChannel.workspace_id)
        .where(
            stale_evidence_condition(unit_evidence_fingerprints(db)),
            Workspace.status != "archived",
        ),
    ).scalar_one()


def workspace_has_stale_catalogue(db: Session, workspace_id: UUID) -> bool:
    """Report whether a workspace stores a channel with stale unit evidence."""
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


def scientific_metric_definitions(db: Session) -> list[dict]:
    """Read the catalog classification that controls scientific chart rendering."""
    rows = (
        db.execute(
            select(MeasurementType.code, MeasurementType.measurement_category).order_by(
                MeasurementType.code
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]
