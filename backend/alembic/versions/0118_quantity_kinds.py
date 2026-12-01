"""Add quantity kinds and classify metrics that use the existing unit catalog (#2510).

Record a metric revision for every classification the upgrade or downgrade changes.
Downgrade retains argon because the preceding schema can store it and rows may use it.
Source profile rules pinned to a revised metric need to be pinned again. The active
pilot catalog plan needs to be registered and activated again against the new catalog.
Alpha needs no corpus reload.

Revision ID: quantity_kinds_20261127_01
Revises: mapping_unit_origin_20261129_01
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op

revision = "quantity_kinds_20261127_01"
down_revision = "mapping_unit_origin_20261129_01"
branch_labels = None
depends_on = None

_CLASSIFICATION = (
    ("od_600", "optical_density", "biomass"),
    ("base_weight", "cumulative_mass_delivered", None),
    ("feed_delivered", "cumulative_mass_delivered", None),
    ("vessel_weight", "vessel_mass", None),
    ("inlet_o2_percent", "inlet_gas_fraction", "oxygen"),
    ("inlet_co2_percent", "inlet_gas_fraction", "carbon_dioxide"),
    ("inlet_n2_percent", "inlet_gas_fraction", "dinitrogen"),
    ("inlet_ar_percent", "inlet_gas_fraction", "argon"),
    ("inlet_h2o_percent", "inlet_gas_fraction", "water"),
    ("o2_percent", "outlet_gas_fraction", "oxygen"),
    ("co2_percent", "outlet_gas_fraction", "carbon_dioxide"),
    ("n2_percent", "outlet_gas_fraction", "dinitrogen"),
    ("ar_percent", "outlet_gas_fraction", "argon"),
    ("h2o_percent", "outlet_gas_fraction", "water"),
    ("our", "volumetric_consumption_rate", "oxygen"),
    ("cer", "volumetric_evolution_rate", "carbon_dioxide"),
    ("o2_uptake_total", "cumulative_net_gas_exchange", "oxygen"),
    ("co2_release_total", "cumulative_net_gas_exchange", "carbon_dioxide"),
    ("broth_density", "density", None),
    ("feed_bottle_mass", "bottle_mass", None),
    ("base_bottle_mass", "bottle_mass", None),
    ("acid_bottle_mass", "bottle_mass", None),
)


def _record_revision(bind, metric_id, note: str) -> None:
    bind.execute(
        sa.text("""
            INSERT INTO metric_revisions
                (measurement_type_id, version, changed_by, snapshot, change_note)
            SELECT id, current_version, :changed_by, jsonb_build_object(
                'code', code, 'name', name, 'description', description,
                'default_unit_id', default_unit_id, 'data_type', data_type,
                'valid_range_min', valid_range_min, 'valid_range_max', valid_range_max,
                'quality_rules', quality_rules, 'metadata_schema', metadata_schema,
                'method', method, 'basis', basis, 'wavelength', wavelength, 'assay_type', assay_type,
                'is_timeseries', is_timeseries, 'alternative_names', alternative_names,
                'measurement_category', measurement_category, 'is_active', is_active,
                'is_reviewed', is_reviewed, 'analysis_role', analysis_role,
                'quantity_kind', quantity_kind, 'species', species, 'reported_as', reported_as,
                'sub_metrics', COALESCE((
                    SELECT jsonb_agg(jsonb_build_object('code', child.code, 'priority', link.priority)
                                     ORDER BY link.priority, child.code)
                    FROM metric_hierarchies link
                    JOIN measurement_types child ON child.id = link.child_metric_id
                    WHERE link.parent_metric_id = parent.id
                ), '[]'::jsonb)
            ), :note
            FROM measurement_types parent WHERE id = :id
        """),
        {"id": metric_id, "changed_by": f"alembic {revision}", "note": note},
    )


def _classify(bind, code: str, kind: str, species: str | None) -> None:
    metric_id = bind.execute(
        sa.text("SELECT id FROM measurement_types WHERE code = :code"), {"code": code}
    ).scalar_one_or_none()
    if metric_id is None:
        return
    _record_revision(bind, metric_id, f"Quantity kind {kind} (revision {revision})")
    bind.execute(
        sa.text("""
            UPDATE measurement_types
            SET quantity_kind = :kind, species = CAST(:species AS varchar),
                reported_as = CASE
                    WHEN CAST(:species AS varchar) IS NULL OR reported_as = :species THEN NULL
                    ELSE reported_as
                END,
                current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = :id
        """),
        {"id": metric_id, "kind": kind, "species": species},
    )


def _lock() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")


def _insert_argon(bind) -> None:
    op.execute("LOCK TABLE species IN SHARE ROW EXCLUSIVE MODE")
    rows = bind.execute(sa.text(
        "SELECT code, name, alternative_names FROM species ORDER BY code"
    )).all()
    if any(row.code == "argon" for row in rows):
        return
    names = {"argon": "Argon", "ar": "Ar"}
    for row in rows:
        for name in (row.code, row.name, *row.alternative_names):
            original = names.get(name.strip().lower())
            if original is not None:
                raise RuntimeError(
                    f"Species {row.code!r} already owns the name {original!r}; "
                    "reconcile the existing species before upgrading"
                )
    bind.execute(
        sa.text("""
            INSERT INTO species (
                code, name, formula, formula_kind, charge, alternative_names,
                inchikey, pubchem_cid, used_by_cells
            ) VALUES (
                :code, :name, :formula, :formula_kind, :charge, CAST(:alternative_names AS jsonb),
                :inchikey, :pubchem_cid, :used_by_cells
            )
        """),
        {
            "code": "argon",
            "name": "Argon",
            "formula": "Ar",
            "formula_kind": "molecular",
            "charge": 0,
            "alternative_names": '["Ar"]',
            "inchikey": "XKRFYHLGVUSROY-UHFFFAOYSA-N",
            "pubchem_cid": 23968,
            "used_by_cells": "not_known",
        },
    )


def upgrade() -> None:
    """Add quantity kinds and argon and classify metrics that already exist."""
    bind = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '5s'")
    # Freeze the species_catalog writer key so revision discovery needs no app imports.
    op.execute("SELECT pg_advisory_xact_lock(2374217051594127590)")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        ALTER TABLE measurement_types
            DROP CONSTRAINT chk_measurement_types_quantity_kind,
            DROP CONSTRAINT chk_measurement_types_species_pairing,
            ADD CONSTRAINT chk_measurement_types_quantity_kind CHECK (quantity_kind IN (
                'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                'optical_density', 'volume', 'cumulative_volume_withdrawn', 'vessel_mass',
                'bottle_mass', 'density', 'cumulative_mass_delivered', 'cumulative_volume_delivered'
            )),
            ADD CONSTRAINT chk_measurement_types_species_pairing CHECK (
                (species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN (
                    'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                    'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                    'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                    'optical_density'
                ))
            )
    """)
    _insert_argon(bind)
    for code, kind, species in _CLASSIFICATION:
        _classify(bind, code, kind, species)


def downgrade() -> None:
    """Clear classifications the preceding revision cannot store and restore its checks."""
    _lock()
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("""
            SELECT id FROM measurement_types WHERE quantity_kind IN (
                'cumulative_amount_removed', 'cumulative_net_gas_exchange', 'inlet_gas_fraction',
                'outlet_gas_fraction', 'volumetric_consumption_rate', 'volumetric_evolution_rate',
                'optical_density', 'vessel_mass', 'bottle_mass', 'density',
                'cumulative_mass_delivered', 'cumulative_volume_delivered'
            ) ORDER BY code
        """)
    ).all()
    for row in rows:
        _record_revision(bind, row.id, f"Quantity kind cleared (revision {revision} downgrade)")
        bind.execute(
            sa.text("""
                UPDATE measurement_types
                SET quantity_kind = NULL, species = NULL, reported_as = NULL,
                    current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = :id
            """),
            {"id": row.id},
        )
    op.execute("""
        ALTER TABLE measurement_types
            DROP CONSTRAINT chk_measurement_types_quantity_kind,
            DROP CONSTRAINT chk_measurement_types_species_pairing,
            ADD CONSTRAINT chk_measurement_types_quantity_kind CHECK (quantity_kind IN (
                'concentration', 'amount_in_vessel', 'cumulative_amount_delivered',
                'volume', 'cumulative_volume_withdrawn'
            )),
            ADD CONSTRAINT chk_measurement_types_species_pairing CHECK (
                (species IS NOT NULL) = (quantity_kind IS NOT NULL AND quantity_kind IN (
                    'concentration', 'amount_in_vessel', 'cumulative_amount_delivered'
                ))
            )
    """)
