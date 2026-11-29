"""Drop measurement_types.molar_mass.

``measurement_types.molar_mass`` is dropped with its values: nothing read it. It was one of
the metric fields unit evidence hashes, so every metric's unit-evidence fingerprint
moves. The upgrade rewrites each recorded fingerprint that is a metric's current one to
that metric's new one, in channel evidence and review groups and in assay evidence and
reviews; a record that was stale before stays stale. No stored point goes stale, so alpha
needs neither a restamp nor a corpus reload.

What still moves is every digest of a whole metric row: a source profile revision's
metric channel rule pins one, so a source read under such a revision refuses its next
ingestion with ``source_profile_rules_stale`` until it pins a new revision; an approved
pilot catalogue plan answers ``catalogue_changed``; and readiness inventories, backups
and source previews record a new catalogue digest.

After the upgrade the operator does two things. Every source profile revision with a
metric rule refuses its next ingestion with ``source_profile_rules_stale`` until its rules
are pinned again. The active pilot catalogue plan answers ``catalogue_changed`` until it is
registered and activated again. Alpha needs no corpus reload and no restamp.

The downgrade adds ``molar_mass`` back empty and rewrites the fingerprints back.

Revision ID: drop_molar_mass_20261127_01
Revises: organisms_20261127_01
Create Date: 2026-11-27
"""

import hashlib
import json
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "drop_molar_mass_20261127_01"
down_revision = "organisms_20261127_01"
branch_labels = None
depends_on = None

_METRIC_FIELDS = (
    "id", "code", "default_unit_id", "data_type", "method", "basis", "wavelength", "assay_type",
)
_UNIT_FIELDS = (
    "id", "symbol", "unit_type", "conversion_factor_numerator", "conversion_factor_denominator",
    "conversion_offset_numerator", "conversion_offset_denominator", "base_unit_id",
)
_MAP = "WITH moves AS (SELECT key AS old, value AS new FROM jsonb_each_text(CAST(:moves AS jsonb))) "
_GROUPS = (
    "jsonb_array_elements(CASE WHEN jsonb_typeof(t.unit_review -> 'groups') = 'array' "
    "THEN t.unit_review -> 'groups' ELSE '[]'::jsonb END) WITH ORDINALITY AS g(item, ordinal)"
)
_REWRITES = (
    (
        "UPDATE measurement_channels AS t SET unit_evidence = jsonb_set(t.unit_evidence, "
        "'{catalogue_fingerprint}', to_jsonb(moves.new)) FROM moves "
        "WHERE t.unit_evidence ->> 'catalogue_fingerprint' = moves.old"
    ),
    (
        "UPDATE measurement_channels AS t SET unit_review = jsonb_set(t.unit_review, "
        "'{groups}', (SELECT jsonb_agg(CASE WHEN moves.new IS NULL THEN g.item "
        "ELSE jsonb_set(g.item, '{catalogue_fingerprint}', to_jsonb(moves.new)) END "
        f"ORDER BY g.ordinal) FROM {_GROUPS} "
        "LEFT JOIN moves ON moves.old = g.item ->> 'catalogue_fingerprint')) "
        f"WHERE EXISTS (SELECT 1 FROM {_GROUPS} "
        "JOIN moves ON moves.old = g.item ->> 'catalogue_fingerprint')"
    ),
    *(
        f"UPDATE assay_results AS t SET metadata = jsonb_set(t.metadata, "
        f"'{{{key},catalogue_fingerprint}}', to_jsonb(moves.new)) FROM moves "
        f"WHERE t.metadata -> '{key}' ->> 'catalogue_fingerprint' = moves.old"
        for key in ("scientific_unit_evidence", "scientific_unit_review")
    ),
)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str,
    ).encode()).hexdigest()


def _fingerprints(connection) -> tuple[dict[str, str], dict[str, str]]:
    """Return each metric's unit-evidence fingerprint with molar_mass and without it."""
    units = [dict(row) for row in connection.execute(sa.text(
        f"SELECT {', '.join(_UNIT_FIELDS)} FROM units ORDER BY id"
    )).mappings()]
    bases = {unit["id"]: unit["base_unit_id"] for unit in units}

    def root(unit_id):
        seen = set()
        while bases[unit_id] is not None:
            if unit_id in seen:
                raise ValueError("Unit conversion cycle detected")
            seen.add(unit_id)
            unit_id = bases[unit_id]
        return unit_id

    trees = defaultdict(list)
    for unit in units:
        trees[root(unit["id"])].append(unit)
    with_mass, without = {}, {}
    for metric in connection.execute(sa.text(
        f"SELECT {', '.join(_METRIC_FIELDS)}, molar_mass FROM measurement_types ORDER BY id"
    )).mappings():
        row = dict(metric)
        unit_id = row["default_unit_id"]
        tree = trees[root(unit_id)] if unit_id is not None else []
        with_mass[str(row["id"])] = _digest({"measurement_types": [row], "units": tree})
        del row["molar_mass"]
        without[str(row["id"])] = _digest({"measurement_types": [row], "units": tree})
    return with_mass, without


def _rewrite(moves: dict[str, str]) -> None:
    bind = op.get_bind()
    for statement in _REWRITES:
        bind.execute(sa.text(_MAP + statement), {"moves": json.dumps(moves)})


def upgrade() -> None:
    """Drop molar_mass and rewrite each current unit-evidence fingerprint."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    with_mass, without = _fingerprints(op.get_bind())
    op.drop_column("measurement_types", "molar_mass")
    _rewrite({with_mass[metric]: without[metric] for metric in with_mass})


def downgrade() -> None:
    """Add molar_mass back empty and rewrite the fingerprints back."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    op.add_column("measurement_types", sa.Column("molar_mass", sa.Float(), nullable=True))
    with_mass, without = _fingerprints(op.get_bind())
    _rewrite({without[metric]: with_mass[metric] for metric in without})
