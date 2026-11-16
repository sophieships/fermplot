"""Stable identity for mutable catalog inputs to scientific representations."""

from collections import defaultdict
from itertools import pairwise
from uuid import UUID

from sqlalchemy import and_, func, or_, select, type_coerce
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Session, attributes

from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    ActivePilotCataloguePlan, DataSource, Measurement, MeasurementNormalized, MeasurementType,
    PilotCatalogueRegistration, ScientificCatalogEpoch, Unit, Workspace,
)
from app.core.digests import ASCII_COMPACT_STR, canonical_digest
from app.schemas.catalogue_readiness import PLAN_SCHEMA_VERSION
from app.services.scientific_eligibility import EVIDENCE_KEY, UnitFingerprints
from app.services.unit_conversion import conversion_root

_METRIC_FIELDS = (
    "id", "code", "default_unit_id", "data_type", "molar_mass", "method", "basis",
    "wavelength", "assay_type",
)
_UNIT_FIELDS = (
    "id", "symbol", "unit_type", "conversion_factor_numerator", "conversion_factor_denominator",
    "conversion_offset_numerator", "conversion_offset_denominator", "base_unit_id",
)

# Read as JSON so the key renders as `->`: the fingerprint indexes are built on the arrow
# form, and the planner does not match the JSONB subscript form to them.
_FINGERPRINT = type_coerce(MeasurementNormalized.norm_metadata, JSON)[EVIDENCE_KEY][
    "catalogue_fingerprint"
].astext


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
        raise CatalogueEpochChanged("Scientific catalogue changed; retry the command.")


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
        .join(ActivePilotCataloguePlan,
              ActivePilotCataloguePlan.registration_id == PilotCatalogueRegistration.id)
        .where(ActivePilotCataloguePlan.id == 1)
    ).scalar_one_or_none()
    if plan is None or plan.get("schema_version") != PLAN_SCHEMA_VERSION:
        return {}
    return {approval["metric_id"]: approval["canonical_unit_id"] for approval in plan["metrics"]
            if approval["absent_unit"] == "adopt_canonical"}


def _conversion_trees(db: Session) -> dict[UUID, list[dict]]:
    """Map each unit's id to the rows of every unit that shares its conversion root."""
    rows = [dict(row) for row in db.execute(
        select(*(Unit.__table__.c[field] for field in _UNIT_FIELDS)).order_by(Unit.id)
    ).mappings().all()]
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
    """Hash value and unit semantics for each metric and its default conversion tree.

    The result also carries the active plan's metrics that adopt their canonical unit for
    observations whose source gave no unit.
    """
    metric_rows = db.execute(
        select(*(MeasurementType.__table__.c[field] for field in _METRIC_FIELDS))
        .order_by(MeasurementType.id)
    ).mappings().all()
    metrics = [dict(row) for row in metric_rows]
    trees = _conversion_trees(db)
    return UnitFingerprints({
        str(metric["id"]): canonical_digest({
            "measurement_types": [metric],
            "units": trees[metric["default_unit_id"]]
            if metric["default_unit_id"] is not None else [],
        }, ASCII_COMPACT_STR)
        for metric in metrics
    }, adopt_canonical=_adopting_metrics(db))


def stale_normalized_condition(unit_fingerprints: dict[str, str]):
    """Use open index ranges for the complement of the current fingerprint set."""
    fingerprints = sorted(set(unit_fingerprints.values()))
    if not fingerprints:
        return _FINGERPRINT.is_not(None)
    return or_(
        _FINGERPRINT < fingerprints[0],
        *(and_(_FINGERPRINT > left, _FINGERPRINT < right)
          for left, right in pairwise(fingerprints)),
        _FINGERPRINT > fingerprints[-1],
    )


def stale_normalized_count(db: Session) -> int:
    """Count stale normalized rows outside archived workspaces, which no principal can open."""
    return db.execute(
        select(func.count()).select_from(MeasurementNormalized)
        .join(DataSource, DataSource.id == MeasurementNormalized.data_source_id)
        .join(Workspace, Workspace.id == DataSource.workspace_id)
        .where(
            stale_normalized_condition(unit_evidence_fingerprints(db)),
            Workspace.status != "archived",
        ),
    ).scalar_one()


def _next_fingerprint(source_id, after=None):
    """Read the smallest recorded fingerprint of one data source above ``after``."""
    query = select(_FINGERPRINT).where(
        MeasurementNormalized.data_source_id == source_id, _FINGERPRINT.is_not(None),
    )
    if after is not None:
        query = query.where(_FINGERPRINT > after)
    return query.order_by(_FINGERPRINT).limit(1).scalar_subquery()


def workspace_has_stale_catalogue(db: Session, workspace_id: UUID) -> bool:
    """Report whether a workspace has curated measurements with stale evidence.

    Walks each of the workspace's data sources through its distinct fingerprints, one
    probe of idx_norm_source_catalogue_fingerprint per value, so the cost follows sources
    times metrics. A range filter over all rows lets the planner bet on an early stale hit
    and scan the table when the workspace has none.
    """
    walk = select(
        DataSource.id.label("source_id"), _next_fingerprint(DataSource.id).label("fingerprint"),
    ).where(DataSource.workspace_id == workspace_id).cte("fingerprint_walk", recursive=True)
    walk = walk.union_all(
        select(walk.c.source_id, _next_fingerprint(walk.c.source_id, walk.c.fingerprint))
        .where(walk.c.fingerprint.is_not(None))
    )
    curated = select(MeasurementNormalized.id).join(
        Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id,
    ).where(
        MeasurementNormalized.data_source_id == walk.c.source_id,
        _FINGERPRINT == walk.c.fingerprint,
        Measurement.workspace_id == workspace_id,
    ).exists()
    current = sorted(set(unit_evidence_fingerprints(db).values()))
    return db.execute(select(
        select(walk.c.source_id)
        .where(walk.c.fingerprint.not_in(current), curated)
        .exists()
    )).scalar_one()


def scientific_metric_definitions(db: Session) -> list[dict]:
    """Read the catalog classification that controls scientific chart rendering."""
    rows = db.execute(select(MeasurementType.code, MeasurementType.measurement_category)
                      .order_by(MeasurementType.code)).mappings().all()
    return [dict(row) for row in rows]
