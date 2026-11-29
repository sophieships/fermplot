"""Add the species catalogue and make a metric's species a key of it.

Two additive tables, platform data: ``species`` (one row per compound, ion, element or
material, keyed by the lower-case code a metric's species already names) and
``species_parts`` (each species a row gives and the moles of it per mole, both ends keys of
``species``). The upgrade seeds the 53 rows of #2508 decisions 6 and 6a from this
revision's own copy of ``app/db/seeds/species.csv``, and a row named by its code, with no
formula, for any other species a metric names. ``measurement_types.species`` then becomes
a key of ``species`` (``ON DELETE RESTRICT``), and ``measurement_types`` gains
``reported_as``, the same key, set only beside a different species.

``species`` and ``species_parts`` advance the scientific catalogue epoch on every write,
as ``measurement_types`` does.

``reported_as`` is outside the unit-evidence fingerprint, so no recorded unit evidence
moves. It joins the metric row, so every digest of a whole metric row moves: a source
profile revision's metric channel rule pins one, so a source read under such a revision
refuses its next ingestion with ``source_profile_rules_stale`` until it pins a new
revision; an approved pilot catalogue plan answers ``catalogue_changed``; and readiness
inventories, backups and source previews record a new catalogue digest.

After the upgrade the operator does two things. Every source profile revision with a
metric rule refuses its next ingestion with ``source_profile_rules_stale`` until its rules
are pinned again. The active pilot catalogue plan answers ``catalogue_changed`` until it is
registered and activated again. ``drop_molar_mass_20261127_01`` asks for the same two
steps, so deploying both revisions together means doing them once. Alpha needs no corpus
reload and no restamp.

The downgrade drops ``reported_as``, the keys and the tables.

Revision ID: species_20261127_01
Revises: drop_molar_mass_20261127_01
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "species_20261127_01"
down_revision = "drop_molar_mass_20261127_01"
branch_labels = None
depends_on = None

_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_SPECIES = (
    ('amino_acids', 'Amino acids', None, None, 0, None, (), None, None, 'yes'),
    ('glucose', 'Glucose', 'C6H12O6', 'molecular', 0, None, ('D-Glucose', 'Dextrose', 'Glucose, anhydrous', 'D-(+)-Glucose', 'D(+)-Glucose', 'Anhydrous dextrose', 'Dextrose anhydrous', 'Glucose anhydrous', 'Corn sugar', 'Grape sugar', 'Glc', 'D-Glucopyranose'), 'WQZGKKKJIJFFOK-GASJEMHNSA-N', 5793, 'yes'),
    ('product', 'Product', None, None, 0, None, (), None, None, 'not_known'),
    ('viable_cells', 'Viable cells', None, None, 0, None, (), None, None, 'not_known'),
    ('lactate', 'Lactate', 'C3H5O3', 'molecular', -1, None, ('L-Lactate', 'L-Lactate anion'), 'JVTAAEKCZFNVCJ-REOHCLBHSA-M', 5460161, 'not_known'),
    ('ammonia', 'Ammonia', 'H3N', 'molecular', 0, None, ('NH3',), 'QGZKDVFQNNGYKY-UHFFFAOYSA-N', 222, 'not_known'),
    ('glutamine', 'Glutamine', 'C5H10N2O3', 'molecular', 0, None, ('L-Glutamine', 'L-(+)-Glutamine', 'Gln'), 'ZDXPYRJPNDTMRX-VKHMYHEASA-N', 5961, 'yes'),
    ('glutamate', 'Glutamate', 'C5H8NO4', 'molecular', -1, None, ('L-Glutamate', 'Glutamate(1-)'), 'WHUUTDBJXJRKMK-VKHMYHEASA-M', 5460299, 'not_known'),
    ('acetate', 'Acetate', 'C2H3O2', 'molecular', -1, None, ('Acetate ion', 'Ethanoate'), 'QTBSBXVTEAMEQO-UHFFFAOYSA-M', 175, 'yes'),
    ('methanol', 'Methanol', 'CH4O', 'molecular', 0, None, ('Methyl alcohol', 'MeOH', 'CH3OH', 'Wood alcohol'), 'OKKJLVBELUTLKV-UHFFFAOYSA-N', 887, 'yes'),
    ('glycerol', 'Glycerol', 'C3H8O3', 'molecular', 0, None, ('Glycerin', 'Glycerine', 'Propane-1,2,3-triol', '1,2,3-Propanetriol'), 'PEDCQBHIVMGVHV-UHFFFAOYSA-N', 753, 'yes'),
    ('ethanol', 'Ethanol', 'C2H6O', 'molecular', 0, None, ('Ethyl alcohol', 'EtOH', 'C2H5OH', 'Absolute ethanol', 'Ethanol absolute', 'Dehydrated ethanol'), 'LFQSCWFLJHTTHZ-UHFFFAOYSA-N', 702, 'yes'),
    ('penicillin', 'Penicillin G', 'C16H18N2O4S', 'molecular', 0, None, ('Benzylpenicillin', 'Penicillin'), 'JGSARLDLIJGVTE-MBNYWOFBSA-N', 5904, 'no'),
    ('biomass', 'Biomass', 'CH1.8O0.5N0.2', 'empirical', 0, 0.047619047619047616, (), None, None, 'not_known'),
    ('nitrogen', 'Nitrogen', 'N', 'molecular', 0, None, (), None, None, 'not_known'),
    ('lactose', 'Lactose', 'C12H22O11', 'molecular', 0, None, ('D-Lactose', 'Lactose, anhydrous', 'Milk sugar'), 'GUBGYTABKSRVRQ-DCSYEGIMSA-N', 6134, 'yes'),
    ('oxygen', 'Oxygen', 'O2', 'molecular', 0, None, ('O2', 'Oxygen gas'), 'MYMOFIZGZYHOMD-UHFFFAOYSA-N', 977, 'not_known'),
    ('carbon_dioxide', 'Carbon dioxide', 'CO2', 'molecular', 0, None, ('CO2', 'Carbon dioxide gas'), 'CURLTUGMZLYLDI-UHFFFAOYSA-N', 280, 'not_known'),
    ('dinitrogen', 'Dinitrogen', 'N2', 'molecular', 0, None, ('N2', 'Nitrogen gas'), 'IJGRMHOSHXDMSA-UHFFFAOYSA-N', 947, 'not_known'),
    ('ammonium', 'Ammonium', 'H4N', 'molecular', 1, None, ('Ammonium ion', 'NH4+'), 'QGZKDVFQNNGYKY-UHFFFAOYSA-O', 223, 'yes'),
    ('water', 'Water', 'H2O', 'molecular', 0, None, ('H2O', 'Distilled water', 'Deionized water', 'Deionised water', 'Purified water', 'Demineralized water', 'Double distilled water', 'ddH2O', 'dH2O'), 'XLYOFNOQVPJJNP-UHFFFAOYSA-N', 962, 'not_known'),
    ('d_glucose_monohydrate', 'D-Glucose monohydrate', 'C6H14O7', 'molecular', 0, None, ('Dextrose monohydrate', 'Glucose monohydrate', 'D-(+)-Glucose monohydrate'), 'SPFMQWBKVUQXJV-BTVCFUMJSA-N', 22814120, 'yes'),
    ('magnesium_sulfate_heptahydrate', 'Magnesium sulfate heptahydrate', 'H14MgO11S', 'molecular', 0, None, ('Magnesium sulphate heptahydrate', 'MgSO4·7H2O', 'MgSO4.7H2O', 'MgSO4 x 7 H2O', 'MgSO4 x 7H2O', 'MgSO4 · 7H2O'), 'WRUGWIBCXHJTDG-UHFFFAOYSA-L', 24843, 'yes'),
    ('calcium_chloride_dihydrate', 'Calcium chloride dihydrate', 'CaCl2H4O2', 'molecular', 0, None, ('Calcium chloride, dihydrate', 'CaCl2·2H2O', 'CaCl2.2H2O', 'CaCl2 x 2 H2O', 'CaCl2 x 2H2O'), 'LLSDKQJKOVVTOJ-UHFFFAOYSA-L', 6093260, 'yes'),
    ('iron_ii_sulfate_heptahydrate', 'Iron(II) sulfate heptahydrate', 'FeH14O11S', 'molecular', 0, None, ('Ferrous sulfate heptahydrate', 'FeSO4·7H2O', 'FeSO4.7H2O', 'FeSO4 x 7 H2O', 'FeSO4 x 7H2O'), 'SURQXAFEQWPFPV-UHFFFAOYSA-L', 62662, 'no'),
    ('zinc_sulfate_heptahydrate', 'Zinc sulfate heptahydrate', 'H14O11SZn', 'molecular', 0, None, ('ZnSO4·7H2O', 'ZnSO4.7H2O', 'ZnSO4 x 7 H2O', 'ZnSO4 x 7H2O'), 'RZLVQBNCHSJZPX-UHFFFAOYSA-L', 62640, 'no'),
    ('copper_ii_sulfate_pentahydrate', 'Copper(II) sulfate pentahydrate', 'CuH10O9S', 'molecular', 0, None, ('Cupric sulfate pentahydrate', 'Copper sulfate pentahydrate', 'CuSO4·5H2O', 'CuSO4.5H2O', 'CuSO4 x 5 H2O', 'CuSO4 x 5H2O'), 'JZCCFEFSEZPSOG-UHFFFAOYSA-L', 24463, 'no'),
    ('manganese_ii_sulfate_monohydrate', 'Manganese(II) sulfate monohydrate', 'H2MnO5S', 'molecular', 0, None, ('Manganese sulfate monohydrate', 'Manganous sulfate monohydrate', 'MnSO4·H2O', 'MnSO4.H2O', 'MnSO4 x H2O'), 'ISPYRSDWRDQNSW-UHFFFAOYSA-L', 177577, 'no'),
    ('cobalt_ii_chloride_hexahydrate', 'Cobalt(II) chloride hexahydrate', 'Cl2CoH12O6', 'molecular', 0, None, ('Cobalt chloride hexahydrate', 'Cobaltous chloride hexahydrate', 'CoCl2·6H2O', 'CoCl2.6H2O', 'CoCl2 x 6 H2O', 'CoCl2 x 6H2O'), 'GFHNAMRJFCEERV-UHFFFAOYSA-L', 24643, 'no'),
    ('ammonium_sulfate', 'Ammonium sulfate', 'H8N2O4S', 'molecular', 0, None, ('(NH4)2SO4', 'Ammonium sulphate', 'Diammonium sulfate'), 'BFNBIHQBYMNNAN-UHFFFAOYSA-N', 6097028, 'yes'),
    ('ammonium_chloride', 'Ammonium chloride', 'ClH4N', 'molecular', 0, None, ('NH4Cl', 'Sal ammoniac'), 'NLXLAEXVIDQMFP-UHFFFAOYSA-N', 25517, 'yes'),
    ('diammonium_hydrogen_phosphate', 'Diammonium hydrogen phosphate', 'H9N2O4P', 'molecular', 0, None, ('(NH4)2HPO4', 'Diammonium phosphate', 'Ammonium phosphate, dibasic'), 'MNNHAPBLZZVQHP-UHFFFAOYSA-N', 24540, 'yes'),
    ('ammonium_dihydrogen_phosphate', 'Ammonium dihydrogen phosphate', 'H6NO4P', 'molecular', 0, None, ('NH4H2PO4', '(NH4)H2PO4'), 'LFVGISIMTYGQHF-UHFFFAOYSA-N', 24402, 'yes'),
    ('potassium_dihydrogen_phosphate', 'Potassium dihydrogen phosphate', 'H2KO4P', 'molecular', 0, None, ('KH2PO4', 'Monopotassium phosphate', 'Potassium phosphate monobasic', 'Potassium phosphate, monobasic', 'Monobasic potassium phosphate'), 'GNSKLFRGEWLPPA-UHFFFAOYSA-M', 516951, 'yes'),
    ('dipotassium_hydrogen_phosphate', 'Dipotassium hydrogen phosphate', 'HK2O4P', 'molecular', 0, None, ('K2HPO4', 'Dipotassium phosphate', 'Potassium phosphate, dibasic', 'Potassium phosphate (dibasic)', 'Dibasic potassium phosphate'), 'ZPWVASYFFYYZEW-UHFFFAOYSA-L', 24450, 'yes'),
    ('disodium_hydrogen_phosphate', 'Disodium hydrogen phosphate', 'HNa2O4P', 'molecular', 0, None, ('Na2HPO4', 'Disodium phosphate', 'Sodium phosphate, dibasic', 'Dibasic sodium phosphate'), 'BNIILDVGGAEEIG-UHFFFAOYSA-L', 24203, 'yes'),
    ('sodium_chloride', 'Sodium chloride', 'ClNa', 'molecular', 0, None, ('NaCl',), 'FAPWRFPIFSIZLT-UHFFFAOYSA-M', 5234, 'yes'),
    ('potassium_chloride', 'Potassium chloride', 'ClK', 'molecular', 0, None, ('KCl',), 'WCUXLLCKKVVCTQ-UHFFFAOYSA-M', 4873, 'yes'),
    ('citric_acid', 'Citric acid', 'C6H8O7', 'molecular', 0, None, ('Citric acid, anhydrous',), 'KRKNYBCHXYNGOX-UHFFFAOYSA-N', 311, 'not_known'),
    ('citric_acid_monohydrate', 'Citric acid monohydrate', 'C6H10O8', 'molecular', 0, None, ('Citric acid·H2O', 'Citric acid x H2O'), 'YASYEJJMZJALEJ-UHFFFAOYSA-N', 22230, 'not_known'),
    ('magnesium', 'Magnesium ion', 'Mg', 'molecular', 2, None, (), 'JLVVSXFLKOJNIY-UHFFFAOYSA-N', 888, 'yes'),
    ('calcium', 'Calcium ion', 'Ca', 'molecular', 2, None, (), 'BHPQYMZQTOCNFJ-UHFFFAOYSA-N', 271, 'yes'),
    ('ferrous', 'Ferrous ion', 'Fe', 'molecular', 2, None, (), 'CWYNVVGOOAEACU-UHFFFAOYSA-N', 27284, 'yes'),
    ('zinc', 'Zinc ion', 'Zn', 'molecular', 2, None, (), 'PTFCDOFLOPIGGS-UHFFFAOYSA-N', 32051, 'yes'),
    ('copper_2', 'Copper(2+)', 'Cu', 'molecular', 2, None, (), 'JPVYNHNXODAKFH-UHFFFAOYSA-N', 27099, 'yes'),
    ('manganese_2', 'Manganese(2+)', 'Mn', 'molecular', 2, None, (), 'WAEMQWOKJMHJLA-UHFFFAOYSA-N', 27854, 'yes'),
    ('cobalt_2', 'Cobalt(2+)', 'Co', 'molecular', 2, None, (), 'XLJKHNWPARRRJB-UHFFFAOYSA-N', 104729, 'yes'),
    ('potassium', 'Potassium ion', 'K', 'molecular', 1, None, (), 'NPYPAHLBTDXSSS-UHFFFAOYSA-N', 813, 'yes'),
    ('sodium', 'Sodium ion', 'Na', 'molecular', 1, None, (), 'FKNQFGJONOIPTF-UHFFFAOYSA-N', 923, 'yes'),
    ('sulfate', 'Sulfate ion', 'O4S', 'molecular', -2, None, (), 'QAOWNCQODCNURD-UHFFFAOYSA-L', 1117, 'yes'),
    ('chloride', 'Chloride ion', 'Cl', 'molecular', -1, None, (), 'VEXZGXHMUGYJMC-UHFFFAOYSA-M', 312, 'yes'),
    ('hydrogen_phosphate', 'Hydrogen phosphate ion', 'HO4P', 'molecular', -2, None, (), 'NBIIXXVUZAFLBC-UHFFFAOYSA-L', 3681305, 'yes'),
    ('dihydrogen_phosphate', 'Dihydrogen phosphate ion', 'H2O4P', 'molecular', -1, None, (), 'NBIIXXVUZAFLBC-UHFFFAOYSA-M', 1003, 'yes'),
)
_PARTS = (
    ('d_glucose_monohydrate', 'glucose', 1.0),
    ('d_glucose_monohydrate', 'water', 1.0),
    ('magnesium_sulfate_heptahydrate', 'water', 7.0),
    ('magnesium_sulfate_heptahydrate', 'sulfate', 1.0),
    ('magnesium_sulfate_heptahydrate', 'magnesium', 1.0),
    ('calcium_chloride_dihydrate', 'water', 2.0),
    ('calcium_chloride_dihydrate', 'chloride', 2.0),
    ('calcium_chloride_dihydrate', 'calcium', 1.0),
    ('iron_ii_sulfate_heptahydrate', 'water', 7.0),
    ('iron_ii_sulfate_heptahydrate', 'sulfate', 1.0),
    ('iron_ii_sulfate_heptahydrate', 'ferrous', 1.0),
    ('zinc_sulfate_heptahydrate', 'water', 7.0),
    ('zinc_sulfate_heptahydrate', 'sulfate', 1.0),
    ('zinc_sulfate_heptahydrate', 'zinc', 1.0),
    ('copper_ii_sulfate_pentahydrate', 'water', 5.0),
    ('copper_ii_sulfate_pentahydrate', 'sulfate', 1.0),
    ('copper_ii_sulfate_pentahydrate', 'copper_2', 1.0),
    ('manganese_ii_sulfate_monohydrate', 'water', 1.0),
    ('manganese_ii_sulfate_monohydrate', 'sulfate', 1.0),
    ('manganese_ii_sulfate_monohydrate', 'manganese_2', 1.0),
    ('cobalt_ii_chloride_hexahydrate', 'water', 6.0),
    ('cobalt_ii_chloride_hexahydrate', 'chloride', 2.0),
    ('cobalt_ii_chloride_hexahydrate', 'cobalt_2', 1.0),
    ('ammonium_sulfate', 'ammonium', 2.0),
    ('ammonium_sulfate', 'sulfate', 1.0),
    ('ammonium_chloride', 'ammonium', 1.0),
    ('ammonium_chloride', 'chloride', 1.0),
    ('diammonium_hydrogen_phosphate', 'ammonium', 2.0),
    ('diammonium_hydrogen_phosphate', 'hydrogen_phosphate', 1.0),
    ('ammonium_dihydrogen_phosphate', 'ammonium', 1.0),
    ('ammonium_dihydrogen_phosphate', 'dihydrogen_phosphate', 1.0),
    ('potassium_dihydrogen_phosphate', 'dihydrogen_phosphate', 1.0),
    ('potassium_dihydrogen_phosphate', 'potassium', 1.0),
    ('dipotassium_hydrogen_phosphate', 'hydrogen_phosphate', 1.0),
    ('dipotassium_hydrogen_phosphate', 'potassium', 2.0),
    ('disodium_hydrogen_phosphate', 'hydrogen_phosphate', 1.0),
    ('disodium_hydrogen_phosphate', 'sodium', 2.0),
    ('sodium_chloride', 'sodium', 1.0),
    ('sodium_chloride', 'chloride', 1.0),
    ('potassium_chloride', 'chloride', 1.0),
    ('potassium_chloride', 'potassium', 1.0),
    ('citric_acid_monohydrate', 'citric_acid', 1.0),
    ('citric_acid_monohydrate', 'water', 1.0),
)
_EPOCH_TABLES = ("species", "species_parts")
_FRACTION = "{0} IS NULL OR ({0} >= 0 AND {0} <= 1)"
_METRIC_CHECK = (
    "chk_measurement_types_reported_as",
    "reported_as IS NULL OR (species IS NOT NULL AND reported_as <> species)",
)


def upgrade() -> None:
    """Create and seed the catalogue and key the metric columns to it."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    bind = op.get_bind()

    species = op.create_table(
        "species",
        sa.Column("code", sa.String(50), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("formula", sa.String(200), nullable=True),
        sa.Column("formula_kind", sa.String(20), nullable=True),
        sa.Column("charge", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("ash_fraction", sa.Float(), nullable=True),
        sa.Column("carbon_fraction", sa.Float(), nullable=True),
        sa.Column("nitrogen_fraction", sa.Float(), nullable=True),
        sa.Column("fraction_source", sa.Text(), nullable=True),
        sa.Column(
            "alternative_names", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("inchikey", sa.String(27), nullable=True),
        sa.Column("pubchem_cid", sa.Integer(), nullable=True),
        sa.Column(
            "used_by_cells", sa.String(20), nullable=False,
            server_default=sa.text("'not_known'"),
        ),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("updated_at", _TIME, nullable=False, server_default=_NOW),
        sa.CheckConstraint("code ~ '^[a-z][a-z0-9_]*$'", name="chk_species_code_format"),
        sa.CheckConstraint(
            "name = btrim(name) AND length(name) > 0", name="chk_species_name_trimmed"
        ),
        sa.CheckConstraint(
            "formula IS NULL OR (formula = btrim(formula) AND length(formula) > 0)",
            name="chk_species_formula_trimmed",
        ),
        sa.CheckConstraint(
            "(formula IS NULL) = (formula_kind IS NULL) "
            "AND (formula_kind IS NULL OR formula_kind IN ('molecular','empirical'))",
            name="chk_species_formula_kind",
        ),
        sa.CheckConstraint("formula IS NOT NULL OR charge = 0", name="chk_species_charge"),
        sa.CheckConstraint(
            "ash_fraction IS NULL OR "
            "(formula_kind = 'empirical' AND ash_fraction >= 0 AND ash_fraction < 1)",
            name="chk_species_ash_fraction",
        ),
        sa.CheckConstraint(
            f"({_FRACTION.format('carbon_fraction')}) "
            f"AND ({_FRACTION.format('nitrogen_fraction')}) "
            "AND coalesce(carbon_fraction, 0) + coalesce(nitrogen_fraction, 0) <= 1",
            name="chk_species_element_fractions",
        ),
        sa.CheckConstraint(
            "formula IS NULL OR (carbon_fraction IS NULL AND nitrogen_fraction IS NULL)",
            name="chk_species_formula_or_fractions",
        ),
        sa.CheckConstraint(
            "(fraction_source IS NOT NULL) = "
            "(carbon_fraction IS NOT NULL OR nitrogen_fraction IS NOT NULL) "
            "AND (fraction_source IS NULL OR "
            "(fraction_source = btrim(fraction_source) AND length(fraction_source) > 0))",
            name="chk_species_fraction_source",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(alternative_names) = 'array'", name="chk_species_alternative_names"
        ),
        sa.CheckConstraint(
            "inchikey ~ '^[A-Z]{14}-[A-Z]{10}-[A-Z]$'", name="chk_species_inchikey_format"
        ),
        sa.CheckConstraint("pubchem_cid > 0", name="chk_species_pubchem_cid_positive"),
        sa.CheckConstraint(
            "used_by_cells IN ('yes','no','not_known')", name="chk_species_used_by_cells"
        ),
        sa.UniqueConstraint("inchikey", name="uq_species_inchikey"),
        sa.UniqueConstraint("pubchem_cid", name="uq_species_pubchem_cid"),
    )
    op.create_index("uq_species_name", "species", [sa.text("lower(name)")], unique=True)
    parts = op.create_table(
        "species_parts",
        sa.Column("species_code", sa.String(50), primary_key=True),
        sa.Column("gives_species", sa.String(50), primary_key=True),
        sa.Column("gives_moles", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["species_code"], ["species.code"], name="species_parts_species_code_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["gives_species"], ["species.code"], name="species_parts_gives_species_fkey",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "gives_moles > 0 AND gives_moles < 'Infinity'::float8",
            name="chk_species_parts_moles",
        ),
        sa.CheckConstraint("species_code <> gives_species", name="chk_species_parts_not_itself"),
    )
    op.create_index("idx_species_parts_gives_species", "species_parts", ["gives_species"])
    op.bulk_insert(species, [
        {
            "code": code, "name": name, "formula": formula, "formula_kind": kind,
            "charge": charge, "ash_fraction": ash, "alternative_names": list(names),
            "inchikey": inchikey, "pubchem_cid": cid, "used_by_cells": used,
        }
        for code, name, formula, kind, charge, ash, names, inchikey, cid, used in _SPECIES
    ])
    op.bulk_insert(parts, [
        {"species_code": code, "gives_species": given, "gives_moles": moles}
        for code, given, moles in _PARTS
    ])
    bind.execute(
        sa.text(
            "INSERT INTO species (code, name) SELECT DISTINCT species, species "
            "FROM measurement_types WHERE species IS NOT NULL "
            "AND species NOT IN (SELECT code FROM species)"
        )
    )
    op.create_foreign_key(
        "measurement_types_species_fkey", "measurement_types", "species", ["species"],
        ["code"], ondelete="RESTRICT",
    )
    op.add_column("measurement_types", sa.Column("reported_as", sa.String(50), nullable=True))
    op.create_foreign_key(
        "measurement_types_reported_as_fkey", "measurement_types", "species",
        ["reported_as"], ["code"], ondelete="RESTRICT",
    )
    op.create_check_constraint(_METRIC_CHECK[0], "measurement_types", _METRIC_CHECK[1])
    for table in _EPOCH_TABLES:
        op.execute(
            f"CREATE TRIGGER trg_{table}_catalog_epoch "
            f"AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.fermplot_advance_scientific_catalog_epoch()"
        )


def downgrade() -> None:
    """Drop reported_as, the keys and the catalogue."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE measurement_types IN ACCESS EXCLUSIVE MODE")
    op.drop_constraint(_METRIC_CHECK[0], "measurement_types", type_="check")
    op.drop_constraint("measurement_types_reported_as_fkey", "measurement_types", type_="foreignkey")
    op.drop_column("measurement_types", "reported_as")
    op.drop_constraint("measurement_types_species_fkey", "measurement_types", type_="foreignkey")
    for table in _EPOCH_TABLES:
        op.execute(f"DROP TRIGGER trg_{table}_catalog_epoch ON public.{table}")
    op.drop_table("species_parts")
    op.drop_table("species")
