"""Scope scientific unit evidence to each metric's conversion tree.

Revision ID: unit_fingerprints_20261014_01
Revises: admin_audit_targets_20261011_01
Create Date: 2026-10-14
"""

import hashlib
import json
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "unit_fingerprints_20261014_01"
down_revision = "admin_audit_targets_20261011_01"
branch_labels = None
depends_on = None

_METRIC_FIELDS = (
    "id", "code", "default_unit_id", "data_type", "molar_mass", "method", "basis",
    "wavelength", "assay_type",
)
_UNIT_FIELDS = (
    "id", "symbol", "unit_type", "conversion_factor_numerator", "conversion_factor_denominator",
    "conversion_offset_numerator", "conversion_offset_denominator", "base_unit_id",
)


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str,
    ).encode()).hexdigest()


def _fingerprints(connection):
    catalog = {
        table: [dict(row) for row in connection.execute(
            sa.text(f"SELECT * FROM {table} ORDER BY id")
        ).mappings()]
        for table in ("measurement_types", "units")
    }
    units = {row["id"]: row for row in catalog["units"]}
    roots = {}
    for unit_id in units:
        current, seen = unit_id, set()
        while True:
            if current in seen:
                raise ValueError("Unit conversion cycle detected")
            seen.add(current)
            unit = units[current]
            if unit["base_unit_id"] is None:
                roots[unit_id] = current
                break
            current = unit["base_unit_id"]
    trees = defaultdict(list)
    for unit in catalog["units"]:
        trees[roots[unit["id"]]].append({field: unit[field] for field in _UNIT_FIELDS})
    fingerprints = {
        str(metric["id"]): _digest({
            "measurement_types": [{field: metric[field] for field in _METRIC_FIELDS}],
            "units": trees[roots[metric["default_unit_id"]]]
            if metric["default_unit_id"] is not None else [],
        })
        for metric in catalog["measurement_types"]
    }
    return _digest(catalog), fingerprints


def _rewrite(*, downgrade):
    connection = op.get_bind()
    global_digest, fingerprints = _fingerprints(connection)
    for table, column, keys in (
        ("measurements_normalized", "norm_metadata", ("scientific_unit_evidence",)),
        ("measurements", "metadata", ("scientific_unit_review",)),
        ("assay_results", "metadata", ("scientific_unit_evidence", "scientific_unit_review")),
    ):
        expression, conditions = f"t.{column}", []
        for key in keys:
            metric_digest = f"(f.fingerprints ->> (t.{column} -> '{key}' ->> 'metric_id'))"
            old, new = (metric_digest, ":global_digest") if downgrade else (":global_digest", metric_digest)
            condition = (
                f"t.{column} -> '{key}' ->> 'catalogue_fingerprint' = {old}"
                f" AND {metric_digest} IS NOT NULL"
            )
            expression = (
                f"CASE WHEN {condition} THEN jsonb_set({expression}, "
                f"'{{{key},catalogue_fingerprint}}', to_jsonb(CAST({new} AS text))) "
                f"ELSE {expression} END"
            )
            conditions.append(f"({condition})")
        connection.execute(sa.text(
            f"UPDATE {table} AS t SET {column} = {expression} "
            "FROM (SELECT CAST(:fingerprints AS jsonb) AS fingerprints) AS f "
            f"WHERE {' OR '.join(conditions)}"
        ), {"global_digest": global_digest, "fingerprints": json.dumps(fingerprints)})


def upgrade() -> None:
    """Rewrite only evidence and reviews current under the global catalogue."""
    _rewrite(downgrade=False)


def downgrade() -> None:
    """Restore the current global digest only for current per-metric records."""
    _rewrite(downgrade=True)
