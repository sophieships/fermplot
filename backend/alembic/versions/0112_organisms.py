"""Add the organism catalogue and a run's declared organism and strain.

One additive table, ``organisms``: platform data, one row per species, keyed by a code
derived from the scientific name and joined to NCBI Taxonomy by its identifier. The
upgrade seeds the 21 species of ``docs/contracts/organisms.md`` with the identifiers
NCBI's E-utilities answered on 2026-11-27. The audit log admits the ``organism`` target.

``runs`` gains a nullable ``organism_code`` (``ON DELETE RESTRICT`` onto the catalogue)
and a nullable free-text ``strain``, which must be trimmed and not empty, and needs an
organism. Every run whose ``metadata.organism`` is one of the eleven strings the
synthetic generator emits takes its code and strain from this revision's own copy of the
corpus table (``app/db/corpus/organisms.py``). The upgrade then removes the
``organism`` key from every run's metadata. A run whose string is outside the table
loses the string and names no organism; that string is the only thing lost. No data
revision moves and ``updated_at`` is left alone, so alpha needs no corpus reload.

Alpha runs per ``metadata.organism`` string, from a read-only query before the merge: not
yet read.

The downgrade writes ``metadata.organism`` back, the original string for the eleven
pairs and otherwise the scientific name and the strain, deletes the ``organism`` audit
rows, which the narrowed target check would refuse, and drops the run columns and the
table.

Revision ID: organisms_20261127_01
Revises: source_profile_idx_20261122_01
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op

revision = "organisms_20261127_01"
down_revision = "source_profile_idx_20261122_01"
branch_labels = None
depends_on = None

_TIME = sa.TIMESTAMP(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")
_SEED = (
    ("escherichia_coli", "Escherichia coli", 562),
    ("bacillus_subtilis", "Bacillus subtilis", 1423),
    ("bacillus_licheniformis", "Bacillus licheniformis", 1402),
    ("corynebacterium_glutamicum", "Corynebacterium glutamicum", 1718),
    ("pseudomonas_putida", "Pseudomonas putida", 303),
    ("saccharomyces_cerevisiae", "Saccharomyces cerevisiae", 4932),
    ("komagataella_phaffii", "Komagataella phaffii", 460519),
    ("yarrowia_lipolytica", "Yarrowia lipolytica", 4952),
    ("penicillium_chrysogenum", "Penicillium chrysogenum", 5076),
    ("penicillium_rubens", "Penicillium rubens", 1108849),
    ("aspergillus_niger", "Aspergillus niger", 5061),
    ("trichoderma_reesei", "Trichoderma reesei", 51453),
    ("cupriavidus_necator", "Cupriavidus necator", 106590),
    ("zymomonas_mobilis", "Zymomonas mobilis", 542),
    ("vibrio_natriegens", "Vibrio natriegens", 691),
    ("clostridium_acetobutylicum", "Clostridium acetobutylicum", 1488),
    ("clostridium_autoethanogenum", "Clostridium autoethanogenum", 84023),
    ("lactococcus_lactis", "Lactococcus lactis", 1358),
    ("streptomyces_coelicolor", "Streptomyces coelicolor", 1902),
    ("cricetulus_griseus", "Cricetulus griseus", 10029),
    ("homo_sapiens", "Homo sapiens", 9606),
)
_CORPUS = (
    ("E. coli BL21(DE3)", "escherichia_coli", "BL21(DE3)"),
    ("E. coli K-12", "escherichia_coli", "K-12"),
    ("CHO-K1", "cricetulus_griseus", "CHO-K1"),
    ("CHO-DG44", "cricetulus_griseus", "CHO-DG44"),
    ("Komagataella phaffii", "komagataella_phaffii", None),
    ("Pichia pastoris MutS", "komagataella_phaffii", "MutS"),
    ("Saccharomyces cerevisiae", "saccharomyces_cerevisiae", None),
    ("Bacillus subtilis", "bacillus_subtilis", None),
    ("Bacillus licheniformis", "bacillus_licheniformis", None),
    ("Penicillium chrysogenum", "penicillium_chrysogenum", None),
    ("Penicillium rubens", "penicillium_rubens", None),
)
_TARGETS = (
    "access_request", "artifact", "artifact_request", "assay_result", "board",
    "curation_action", "data_source", "delegated_credential", "experiment",
    "ingestion_job", "measurement", "metric", "metric_quality_rules", "metric_mapping",
    "pilot_catalogue_plan", "process_phase", "report_publication", "response_job",
    "retained_storage", "run", "run_event", "sample", "scientific_rate_unit",
    "source_profile", "system_setting", "unit", "upload", "user",
)
_CHECKS = (
    (
        "chk_runs_strain_trimmed",
        "strain IS NULL OR (strain = btrim(strain) AND length(strain) > 0)",
    ),
    ("chk_runs_strain_needs_organism", "strain IS NULL OR organism_code IS NOT NULL"),
)


def _audit_targets(values: tuple[str, ...]) -> None:
    members = ", ".join(f"'{value}'" for value in sorted(values))
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute("ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check "
               f"CHECK (target_type IN ({members}))")


def _corpus_values() -> tuple[str, dict[str, str | None]]:
    rows = ", ".join(
        f"(CAST(:organism_{index} AS text), CAST(:code_{index} AS varchar(50)), "
        f"CAST(:strain_{index} AS varchar(200)))"
        for index in range(len(_CORPUS))
    )
    parameters: dict[str, str | None] = {}
    for index, (organism, code, strain) in enumerate(_CORPUS):
        parameters |= {
            f"organism_{index}": organism, f"code_{index}": code, f"strain_{index}": strain
        }
    return f"(VALUES {rows}) AS corpus (organism, code, strain)", parameters


def upgrade() -> None:
    """Create and seed the catalogue, add the run columns and move the corpus strings onto them."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    organisms = op.create_table(
        "organisms",
        sa.Column("code", sa.String(50), primary_key=True),
        sa.Column("scientific_name", sa.String(200), nullable=False),
        sa.Column("ncbi_taxonomy_id", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", _TIME, nullable=False, server_default=_NOW),
        sa.Column("updated_at", _TIME, nullable=False, server_default=_NOW),
        sa.CheckConstraint("code ~ '^[a-z][a-z0-9_]*$'", name="chk_organisms_code_format"),
        sa.CheckConstraint(
            "scientific_name = btrim(scientific_name) AND length(scientific_name) > 0",
            name="chk_organisms_scientific_name_trimmed",
        ),
        sa.CheckConstraint(
            "ncbi_taxonomy_id > 0", name="chk_organisms_ncbi_taxonomy_id_positive"
        ),
        sa.UniqueConstraint("ncbi_taxonomy_id", name="uq_organisms_ncbi_taxonomy_id"),
    )
    op.create_index(
        "uq_organisms_scientific_name",
        "organisms",
        [sa.text("lower(scientific_name)")],
        unique=True,
    )
    op.bulk_insert(
        organisms,
        [
            {"code": code, "scientific_name": name, "ncbi_taxonomy_id": taxonomy_id}
            for code, name, taxonomy_id in _SEED
        ],
    )
    _audit_targets((*_TARGETS, "organism"))

    op.add_column("runs", sa.Column("organism_code", sa.String(50), nullable=True))
    op.add_column("runs", sa.Column("strain", sa.String(200), nullable=True))
    op.create_foreign_key(
        "runs_organism_code_fkey", "runs", "organisms", ["organism_code"], ["code"],
        ondelete="RESTRICT",
    )
    for name, condition in _CHECKS:
        op.create_check_constraint(name, "runs", condition)

    corpus, parameters = _corpus_values()
    bind = op.get_bind()
    bind.execute(
        sa.text(
            f"UPDATE runs SET organism_code = corpus.code, strain = corpus.strain FROM {corpus} "
            "WHERE runs.metadata ->> 'organism' = corpus.organism"
        ),
        parameters,
    )
    op.execute("UPDATE runs SET metadata = metadata - 'organism' WHERE metadata ? 'organism'")


def downgrade() -> None:
    """Write the organism string back into metadata and drop the columns and the catalogue."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE runs SET metadata = COALESCE(runs.metadata, '{}'::jsonb) "
            "|| jsonb_build_object('organism', "
            "concat_ws(' ', organisms.scientific_name, runs.strain)) "
            "FROM organisms WHERE runs.organism_code = organisms.code"
        )
    )
    corpus, parameters = _corpus_values()
    bind.execute(
        sa.text(
            "UPDATE runs SET metadata = runs.metadata "
            f"|| jsonb_build_object('organism', corpus.organism) FROM {corpus} "
            "WHERE runs.organism_code = corpus.code "
            "AND runs.strain IS NOT DISTINCT FROM corpus.strain"
        ),
        parameters,
    )
    for name, _condition in _CHECKS:
        op.drop_constraint(name, "runs", type_="check")
    op.drop_constraint("runs_organism_code_fkey", "runs", type_="foreignkey")
    op.drop_column("runs", "strain")
    op.drop_column("runs", "organism_code")
    op.execute("DELETE FROM audit_logs WHERE target_type = 'organism'")
    _audit_targets(_TARGETS)
    op.drop_table("organisms")
