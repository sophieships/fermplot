"""Stable identity for mutable catalog inputs to scientific representations."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Unit


def scientific_catalog_fingerprint(db: Session) -> str:
    """Hash catalog rows from the caller's scientific read snapshot."""
    catalog = {}
    for model in (MeasurementType, Unit):
        table = model.__table__
        rows = db.execute(select(table).order_by(table.c.id)).mappings().all()
        catalog[table.name] = [dict(row) for row in rows]
    encoded = json.dumps(catalog, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def scientific_metric_definitions(db: Session) -> list[dict]:
    """Read the catalog classification that controls scientific chart rendering."""
    rows = db.execute(select(MeasurementType.code, MeasurementType.measurement_category)
                      .order_by(MeasurementType.code)).mappings().all()
    return [dict(row) for row in rows]
