"""Allow balance manifests and seed the repeat advisory convention.

Alpha needs no corpus reload. Downgrade refuses while a balance manifest exists.

Revision ID: balance_manifests_20261207
Revises: balance_specs_20261207
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "balance_manifests_20261207"
down_revision = "balance_specs_20261207"
branch_labels = None
depends_on = None

_MANIFESTS = "scientific_input_manifests"
_PINS = "scientific_manifest_acquisitions"
_VERSION_CHECK = "chk_scientific_manifest_version"
_CONVENTIONS = "analysis_convention_versions"
_CONVENTION_ID = "e374c379-445d-4dcf-a04a-bad7a90ad229"
_CONVENTION_GUARD = "trg_analysis_convention_versions_immutable"


def _manifest_check(versions: str) -> None:
    op.drop_constraint(_VERSION_CHECK, _MANIFESTS, type_="check")
    op.create_check_constraint(
        _VERSION_CHECK, _MANIFESTS, f"schema_version {versions} AND root_sha256 ~ '^[0-9a-f]{{64}}$'"
    )


def upgrade() -> None:
    """Create the immutable balance acquisition pins and add the advisory convention."""
    from app.core.digests import ARTIFACT_V1, canonical_bytes, sha256_hex

    _manifest_check("IN (1, 2)")
    op.create_unique_constraint(
        "uq_scientific_manifest_run", _MANIFESTS, ["id", "workspace_id", "run_id"]
    )
    op.create_table(
        _PINS,
        sa.Column("manifest_id", sa.Uuid(), primary_key=True),
        sa.Column("input_key", sa.Text(), primary_key=True),
        sa.Column("acquisition_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["manifest_id", "workspace_id", "run_id"],
            [f"{_MANIFESTS}.{key}" for key in ("id", "workspace_id", "run_id")],
            name="scientific_manifest_input_manifest_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="scientific_manifest_input_acquisition_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("idx_scientific_manifest_input_acquisition", _PINS, ["acquisition_id"])
    op.execute(f"""
        CREATE TRIGGER retained_atomic_attachment BEFORE INSERT ON public.{_PINS}
          FOR EACH ROW EXECUTE FUNCTION public.guard_retained_graph_attachment();
        CREATE TRIGGER retained_immutable BEFORE UPDATE OR DELETE ON public.{_PINS}
          FOR EACH ROW EXECUTE FUNCTION public.reject_retained_evidence_change();
        CREATE TRIGGER retained_no_truncate BEFORE TRUNCATE ON public.{_PINS}
          FOR EACH STATEMENT EXECUTE FUNCTION public.reject_retained_evidence_change();
    """)
    document = canonical_bytes(
        {"schema_version": 1, "confidence_level": 0.95, "power": 0.80,
         "repeat_relative_difference": 0.10},
        ARTIFACT_V1,
    )
    op.execute(f"ALTER TABLE {_CONVENTIONS} DISABLE TRIGGER {_CONVENTION_GUARD}")
    op.execute(
        sa.text(f"""
            INSERT INTO {_CONVENTIONS} (id, version, document, document_digest, reason, actor_name)
            VALUES ('{_CONVENTION_ID}', 2, CAST(:document AS jsonb), :digest,
                    'Add a relative spread advisory for balance assay repeats.', 'system')
            ON CONFLICT (id) DO UPDATE
            SET document = excluded.document, document_digest = excluded.document_digest
        """).bindparams(document=document.decode(), digest=sha256_hex(document))
    )
    op.execute(f"ALTER TABLE {_CONVENTIONS} ENABLE TRIGGER {_CONVENTION_GUARD}")


def downgrade() -> None:
    """Restore scalar-only manifests if retained evidence permits it."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"LOCK TABLE {_MANIFESTS} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {_MANIFESTS} WHERE schema_version = 2 LIMIT 1")):
        raise RuntimeError("Retained balance manifests require restoring a compatible backup")
    op.drop_table(_PINS)
    op.drop_constraint("uq_scientific_manifest_run", _MANIFESTS, type_="unique")
    _manifest_check("= 1")
    op.execute(f"""
        ALTER TABLE {_CONVENTIONS} DISABLE TRIGGER {_CONVENTION_GUARD};
        DELETE FROM {_CONVENTIONS} WHERE id = '{_CONVENTION_ID}' AND NOT EXISTS (
            SELECT 1 FROM experiment_analysis_plan_revisions
            WHERE convention_version_id = '{_CONVENTION_ID}'
        );
        UPDATE {_CONVENTIONS} SET (document, document_digest) =
            (SELECT document, document_digest FROM {_CONVENTIONS} WHERE version = 1)
        WHERE id = '{_CONVENTION_ID}';
        ALTER TABLE {_CONVENTIONS} ENABLE TRIGGER {_CONVENTION_GUARD};
    """)
