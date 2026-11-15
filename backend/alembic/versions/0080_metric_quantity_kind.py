"""Give a metric the kind of quantity it reports and the species it is a quantity of.

``measurement_types`` gains ``quantity_kind`` and ``species``, both nullable, and three
checks: the kind is one of the five in the vocabulary, the species is a lower-case code,
and a species is present exactly when the kind is an amount of one (``concentration``,
``amount_in_vessel``, ``cumulative_amount_delivered``). A metric with no kind is
unclassified.

The seeded metrics that state an amount or a volume are classified, and ``product`` is
renamed from "Cumulative product mass" to "Product mass in vessel" with a description of
what it is; the old name joins its alternative names so a header carrying it still
resolves. A ``product`` an operator already renamed keeps its name, description and
alternative names and is classified like the rest. Each changed metric gets a
``metric_revisions`` snapshot of its previous definition and a version bump, as every
catalogue edit does. A missing metric is skipped; a fresh database seeds the catalogue
after migrating.

No observation, mapping or evidence row is written, and the per-metric unit-evidence
fingerprint does not read the new columns, so no normalized row goes stale and alpha needs
no corpus reload. The whole-catalogue digests do hash the new columns: every registered
pilot catalogue plan answers ``catalogue_changed`` until it is reviewed, registered and
activated again, and a catalogue fingerprint a client or an export pinned before this
revision no longer matches. The global catalogue epoch advances through the existing
triggers.

Downgrade drops the two columns and their checks, which loses the classification; the seed
and this revision both restore it. It keeps the rename and the revisions: the previous
schema holds them unchanged.

Revision ID: metric_quantity_20261115_01
Revises: parser_csv_v3_20261114_01
Create Date: 2026-11-15
"""

import sqlalchemy as sa
from alembic import op

revision = "metric_quantity_20261115_01"
down_revision = "parser_csv_v3_20261114_01"
branch_labels = None
depends_on = None

_AMOUNT_KINDS = "'concentration','amount_in_vessel','cumulative_amount_delivered'"
_CHECKS = (
    (
        "chk_measurement_types_quantity_kind",
        f"quantity_kind IN ({_AMOUNT_KINDS},'volume','cumulative_volume_withdrawn')",
    ),
    ("chk_measurement_types_species_format", "species ~ '^[a-z][a-z0-9_]*$'"),
    (
        "chk_measurement_types_species_pairing",
        (
            "(species IS NOT NULL) = "
            f"(quantity_kind IS NOT NULL AND quantity_kind IN ({_AMOUNT_KINDS}))"
        ),
    ),
)
_CLASSIFICATION = (
    ("glucose", "glucose", "concentration"),
    ("amino_acids", "amino_acids", "concentration"),
    ("lactate_conc", "lactate", "concentration"),
    ("ammonia_conc", "ammonia", "concentration"),
    ("glutamine_conc", "glutamine", "concentration"),
    ("glutamate_conc", "glutamate", "concentration"),
    ("acetate_conc", "acetate", "concentration"),
    ("methanol_conc", "methanol", "concentration"),
    ("glycerol_conc", "glycerol", "concentration"),
    ("ethanol_conc", "ethanol", "concentration"),
    ("penicillin_conc", "penicillin", "concentration"),
    ("lactose_conc", "lactose", "concentration"),
    ("total_nitrogen", "nitrogen", "concentration"),
    ("product_concentration", "product", "concentration"),
    ("dry_cell_weight", "biomass", "concentration"),
    ("viable_cell_density", "viable_cells", "concentration"),
    ("product", "product", "amount_in_vessel"),
    ("glucose_delivered", "glucose", "cumulative_amount_delivered"),
    ("amino_acids_delivered", "amino_acids", "cumulative_amount_delivered"),
    ("glycerol_delivered", "glycerol", "cumulative_amount_delivered"),
    ("methanol_delivered", "methanol", "cumulative_amount_delivered"),
    ("vessel_volume", None, "volume"),
    ("sampled_volume", None, "cumulative_volume_withdrawn"),
)
_PRODUCT_OLD_NAME = "Cumulative product mass"
_PRODUCT_NAME = "Product mass in vessel"
_PRODUCT_DESCRIPTION = (
    "Product mass in the vessel: product concentration times broth volume. "
    "It falls when broth is sampled."
)
_SNAPSHOT_FIELDS = (
    "code", "name", "description", "default_unit_id", "data_type", "valid_range_min",
    "valid_range_max", "quality_rules", "metadata_schema", "molar_mass", "method", "basis",
    "wavelength", "assay_type", "is_timeseries", "alternative_names",
    "measurement_category", "is_active", "is_reviewed", "analysis_role", "quantity_kind",
    "species",
)


def _classify(bind, code: str, species: str | None, kind: str) -> None:
    metric_id = bind.execute(
        sa.text("SELECT id FROM measurement_types WHERE code = :code"), {"code": code}
    ).scalar_one_or_none()
    if metric_id is None:
        return
    snapshot = ", ".join(f"'{field}', {field}" for field in _SNAPSHOT_FIELDS)
    bind.execute(
        sa.text(
            "INSERT INTO metric_revisions "
            "(measurement_type_id, version, changed_by, snapshot, change_note) "
            f"SELECT id, current_version, :changed_by, jsonb_build_object({snapshot}), :note "
            "FROM measurement_types WHERE id = :id"
        ),
        {
            "id": metric_id,
            "changed_by": f"alembic {revision}",
            "note": f"Quantity kind {kind} (revision {revision})",
        },
    )
    bind.execute(
        sa.text(
            "UPDATE measurement_types SET quantity_kind = :kind, species = :species, "
            "current_version = current_version + 1, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = :id"
        ),
        {"id": metric_id, "kind": kind, "species": species},
    )
    if code == "product":
        bind.execute(
            sa.text(
                "UPDATE measurement_types SET name = :name, description = :description, "
                "alternative_names = CASE "
                "WHEN jsonb_typeof(alternative_names) IS DISTINCT FROM 'array' "
                "THEN jsonb_build_array(CAST(:old AS text)) "
                "WHEN jsonb_exists(alternative_names, :old) THEN alternative_names "
                "ELSE alternative_names || jsonb_build_array(CAST(:old AS text)) END "
                "WHERE id = :id AND name = :old"
            ),
            {
                "id": metric_id,
                "name": _PRODUCT_NAME,
                "description": _PRODUCT_DESCRIPTION,
                "old": _PRODUCT_OLD_NAME,
            },
        )


def upgrade() -> None:
    """Add the two columns and their checks, then classify the seeded metrics."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("measurement_types", sa.Column("quantity_kind", sa.String(40), nullable=True))
    op.add_column("measurement_types", sa.Column("species", sa.String(50), nullable=True))
    for name, condition in _CHECKS:
        op.create_check_constraint(name, "measurement_types", condition)
    bind = op.get_bind()
    for code, species, kind in _CLASSIFICATION:
        _classify(bind, code, species, kind)


def downgrade() -> None:
    """Drop the classification; keep the rename and the revisions."""
    for name, _ in _CHECKS:
        op.drop_constraint(name, "measurement_types", type_="check")
    op.drop_column("measurement_types", "species")
    op.drop_column("measurement_types", "quantity_kind")
