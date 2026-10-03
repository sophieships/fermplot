"""Stable identity for mutable catalog inputs to scientific representations."""

from uuid import UUID

from sqlalchemy import bindparam, func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    Measurement, MeasurementNormalized, MeasurementType, ScientificCatalogEpoch, Unit,
)
from app.services.catalogue_json import canonical_digest
from app.services.scientific_eligibility import EVIDENCE_KEY

_STALE_NORMALIZED = (
    MeasurementNormalized.norm_metadata[EVIDENCE_KEY]["catalogue_fingerprint"].astext
    != bindparam("catalogue_fingerprint")
)


class CatalogueEpochChanged(RuntimeError):
    """The catalogue changed while scientific publication inputs were assembled."""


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
    return canonical_digest(catalog, default=str)


def stale_normalized_count(db: Session, catalogue_fingerprint: str) -> int:
    """Count normalized rows with an outdated, non-null catalogue fingerprint."""
    return db.execute(
        select(func.count()).select_from(MeasurementNormalized).where(_STALE_NORMALIZED),
        {"catalogue_fingerprint": catalogue_fingerprint},
    ).scalar_one()


def workspace_has_stale_catalogue(db: Session, workspace_id: UUID) -> bool:
    """Report whether a workspace has curated measurements with stale evidence."""
    return db.execute(
        select(select(Measurement.id).join(
            MeasurementNormalized,
            Measurement.normalized_measurement_id == MeasurementNormalized.id,
        ).where(Measurement.workspace_id == workspace_id, _STALE_NORMALIZED).exists()),
        {"catalogue_fingerprint": scientific_catalog_fingerprint(db)},
    ).scalar_one()


def scientific_metric_definitions(db: Session) -> list[dict]:
    """Read the catalog classification that controls scientific chart rendering."""
    rows = db.execute(select(MeasurementType.code, MeasurementType.measurement_category)
                      .order_by(MeasurementType.code)).mappings().all()
    return [dict(row) for row in rows]
