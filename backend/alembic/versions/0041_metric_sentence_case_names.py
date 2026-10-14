"""Sentence-case the seeded metric names still stored under their Title Case seed name.

A row is renamed only when its code and name both match the old seed entry. The version
is left alone and no metric revision is written: historical readiness admits an
observation only when its metric version equals the metric's current version, and a
revision snapshot needs a version bump (metric_revisions is unique on metric and version).

Revision ID: metric_sentence_case_20261014_01
Revises: admin_audit_targets_20261011_01
Create Date: 2026-10-14
"""

import sqlalchemy as sa
from alembic import op

revision = "metric_sentence_case_20261014_01"
down_revision = "admin_audit_targets_20261011_01"
branch_labels = None
depends_on = None


RENAMES = (
    ("amino_acids", "Amino Acids Concentration", "Amino acids concentration"),
    ("amino_acids_delivered", "Amino Acids Delivered", "Amino acids delivered"),
    ("do", "Dissolved Oxygen", "Dissolved oxygen"),
    ("agitation", "Agitation Rate", "Agitation rate"),
    ("od_600", "Optical Density (600nm)", "Optical density (600nm)"),
    ("glucose", "Glucose Concentration", "Glucose concentration"),
    ("product", "Cumulative Product Mass", "Cumulative product mass"),
    ("glucose_delivered", "Glucose Delivered", "Glucose delivered"),
    ("base_weight", "Base Weight", "Base weight"),
    ("vessel_weight", "Vessel Weight", "Vessel weight"),
    ("sampled_volume", "Sampled Volume", "Sampled volume"),
    ("vessel_volume", "Vessel Volume", "Vessel volume"),
    ("airflow_lpm", "Air Flow Rate", "Air flow rate"),
    ("co2_percent", "CO2 Off-gas", "CO2 off-gas"),
    ("o2_percent", "O2 Off-gas", "O2 off-gas"),
    ("viable_cell_density", "Viable Cell Density", "Viable cell density"),
    ("viability_percent", "Cell Viability", "Cell viability"),
    ("lactate_conc", "Lactate Concentration", "Lactate concentration"),
    ("ammonia_conc", "Ammonia Concentration", "Ammonia concentration"),
    ("glutamine_conc", "Glutamine Concentration", "Glutamine concentration"),
    ("glutamate_conc", "Glutamate Concentration", "Glutamate concentration"),
    ("acetate_conc", "Acetate Concentration", "Acetate concentration"),
    ("methanol_conc", "Methanol Concentration", "Methanol concentration"),
    ("glycerol_conc", "Glycerol Concentration", "Glycerol concentration"),
    ("ethanol_conc", "Ethanol Concentration", "Ethanol concentration"),
    ("penicillin_conc", "Penicillin Concentration", "Penicillin concentration"),
    ("product_concentration", "Product Concentration", "Product concentration"),
    ("ivcd", "Integrated Viable Cell Density", "Integrated viable cell density"),
    ("cell_specific_productivity", "Cell Specific Productivity", "Cell specific productivity"),
    ("cell_diameter", "Cell Diameter", "Cell diameter"),
    ("feed_delivered", "Feed Delivered", "Feed delivered"),
    ("glycerol_delivered", "Glycerol Delivered", "Glycerol delivered"),
    ("methanol_delivered", "Methanol Delivered", "Methanol delivered"),
    ("our", "Oxygen Uptake Rate", "Oxygen uptake rate"),
    ("cer", "Carbon Evolution Rate", "Carbon evolution rate"),
    ("foam_proxy", "Foam Proxy", "Foam proxy"),
    ("broth_viscosity", "Broth Viscosity", "Broth viscosity"),
    ("dry_cell_weight", "Dry Cell Weight", "Dry cell weight"),
    ("total_nitrogen", "Total Nitrogen", "Total nitrogen"),
    ("protease_activity", "Protease Activity", "Protease activity"),
    ("lactose_conc", "Lactose Concentration", "Lactose concentration"),
)

_RENAME = sa.text(
    "UPDATE measurement_types SET name = :to_name WHERE code = :code AND name = :from_name"
)


def upgrade() -> None:
    for code, title_case, sentence_case in RENAMES:
        op.get_bind().execute(
            _RENAME, {"code": code, "from_name": title_case, "to_name": sentence_case}
        )


def downgrade() -> None:
    for code, title_case, sentence_case in RENAMES:
        op.get_bind().execute(
            _RENAME, {"code": code, "from_name": sentence_case, "to_name": title_case}
        )
