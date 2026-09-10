"""Add immutable report publications, their ordered item pins and citation pins.

Revision ID: report_publication_20260906_01
Revises: report_exports_20260906_01
Create Date: 2026-09-06

Three additive tables, the ``report_publication`` audit target type, and a
same-workspace foreign key from export requests to their immutable publication.
No existing row is rewritten or seeded.

A publication is an edition of a document board frozen at one transaction: its board
identity and asserted revision, its ordered item pins, the complete manifest and the
publisher. Every pin reaches the artifact graph through the materialization's own
``(id, version_id, artifact_id, workspace_id)`` key, so an edition can never name a
materialization that belongs to another artifact or definition, and a narrative citation
can only name the exact materialization the cited item pinned in the same edition.
Every reference is ``ON DELETE RESTRICT``. Triggers refuse UPDATE, DELETE and TRUNCATE
on all three tables. The board owner is enforced through its composite key.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "report_publication_20260906_01"
down_revision = "report_exports_20260906_01"
branch_labels = None
depends_on = None

_UUID = UUID(as_uuid=True)
_TIME = sa.TIMESTAMP(timezone=True)
_DIGEST = "~ '^[0-9a-f]{64}$'"

PREVIOUS_TARGET_TYPES = (
    "access_request",
    "artifact",
    "artifact_request",
    "assay_result",
    "board",
    "curation_action",
    "data_source",
    "delegated_credential",
    "derived_metric",
    "experiment",
    "ingestion_job",
    "measurement",
    "metric",
    "metric_quality_rules",
    "metric_mapping",
    "pilot_catalogue_plan",
    "process_phase",
    "report_export",
    "response_job",
    "retained_storage",
    "run",
    "run_event",
    "sample",
    "screening_import",
    "upload",
    "user",
)
TARGET_TYPES = tuple(sorted(PREVIOUS_TARGET_TYPES + ("report_publication",)))

ITEM_LIMIT = 24
CHART_PANEL_LIMIT = 24
RETAINED_POINT_LIMIT = 96_000
MANIFEST_BYTES = 24 * 1024 * 1024
LAYOUT_BYTES = 4 * 1024
KINDS = "('timeseries:v1','response_table:v1','kpi:v1','markdown:v1')"

# A publisher is a human: a signed session or the registered development identity.
# A service principal's API key cannot satisfy this even where the route exists.
_PUBLISHER_CHECK = (
    "principal_type = 'user' AND ("
    "(credential_kind = 'session' AND session_id IS NOT NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL) OR "
    "(credential_kind = 'development' AND session_id IS NULL "
    "AND credential_expires_at IS NULL AND api_key_fingerprint IS NULL))"
)

_GUARD = """
CREATE FUNCTION public.fermplot_guard_report_publication() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'report publications are immutable' USING ERRCODE = '23514';
END $$;
"""


_INSERT_GUARDS = """
CREATE FUNCTION public.fermplot_record_report_publication_transaction() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.publishing_transaction_id := txid_current();
    RETURN NEW;
END $$;
CREATE TRIGGER trg_report_publications_transaction BEFORE INSERT ON public.report_publications
FOR EACH ROW EXECUTE FUNCTION public.fermplot_record_report_publication_transaction();

CREATE FUNCTION public.fermplot_guard_report_publication_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.report_publications
        WHERE id = NEW.publication_id AND workspace_id = NEW.workspace_id
          AND publishing_transaction_id = txid_current()
    ) THEN
        RAISE EXCEPTION 'report publication pins are closed after publishing'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""


def _replace_audit_target_types(values: tuple[str, ...]) -> None:
    members = ", ".join(f"('{value}'::character varying)::text" for value in values)
    op.execute("ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_type_check")
    op.execute(
        "ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_type_check"
        f" CHECK ((target_type)::text = ANY (ARRAY[{members}]))"
    )


def _immutable(table: str) -> None:
    op.execute(
        f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION fermplot_guard_report_publication()"
    )
    op.execute(
        f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION fermplot_guard_report_publication()"
    )


def _create_publications() -> None:
    op.create_table(
        "report_publications",
        sa.Column("id", _UUID, primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("board_id", _UUID, nullable=False),
        sa.Column("board_revision", sa.BigInteger, nullable=False),
        sa.Column("edition_number", sa.Integer, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("item_count", sa.Integer, nullable=False),
        sa.Column("chart_panel_count", sa.Integer, nullable=False),
        sa.Column("retained_point_count", sa.BigInteger, nullable=False),
        sa.Column("catalogue_epoch", sa.BigInteger, nullable=False),
        sa.Column("manifest", JSONB, nullable=False),
        sa.Column("manifest_bytes", sa.Integer, nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("renderer_profile", sa.String(32), nullable=False),
        sa.Column("acknowledged_narrative", sa.Boolean, nullable=False),
        sa.Column("acknowledged_sources", sa.Boolean, nullable=False),
        sa.Column("acknowledged_warnings", sa.Boolean, nullable=False),
        sa.Column("acknowledged_pins", sa.Boolean, nullable=False),
        sa.Column("principal_id", _UUID, nullable=False),
        sa.Column("principal_type", sa.String(10), nullable=False),
        sa.Column("actor_name", sa.String(255), nullable=False),
        sa.Column("credential_kind", sa.String(12), nullable=False),
        sa.Column("session_id", _UUID, nullable=True),
        sa.Column("credential_expires_at", _TIME, nullable=True),
        sa.Column("api_key_fingerprint", sa.String(64), nullable=True),
        sa.Column("receipt_id", _UUID, nullable=False),
        sa.Column("published_at", _TIME, nullable=False),
        sa.Column(
            "publishing_transaction_id",
            sa.BigInteger,
            nullable=False,
            server_default=sa.text("txid_current()"),
        ),
        sa.Column(
            "created_at", _TIME, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.ForeignKeyConstraint(
            ["board_id", "workspace_id"],
            ["boards.id", "boards.workspace_id"],
            name="report_publications_board_fkey",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "workspace_id", name="uq_report_publications_id_workspace"),
        sa.UniqueConstraint(
            "board_id", "edition_number", name="uq_report_publications_edition"
        ),
        sa.CheckConstraint(
            "mode = 'document' AND board_revision > 0 AND edition_number > 0 "
            "AND length(title) BETWEEN 1 AND 200 AND catalogue_epoch >= 0",
            name="chk_report_publications_identity",
        ),
        sa.CheckConstraint(
            f"item_count BETWEEN 1 AND {ITEM_LIMIT} "
            f"AND chart_panel_count BETWEEN 0 AND {CHART_PANEL_LIMIT} "
            f"AND retained_point_count BETWEEN 0 AND {RETAINED_POINT_LIMIT}",
            name="chk_report_publications_budget",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(manifest) = 'object' "
            f"AND manifest_bytes BETWEEN 1 AND {MANIFEST_BYTES} "
            f"AND octet_length(manifest::text) <= {MANIFEST_BYTES} "
            f"AND manifest_hash {_DIGEST} AND renderer_profile = 'publication-v1'",
            name="chk_report_publications_manifest",
        ),
        sa.CheckConstraint(
            "acknowledged_narrative AND acknowledged_sources "
            "AND acknowledged_warnings AND acknowledged_pins",
            name="chk_report_publications_acknowledged",
        ),
        sa.CheckConstraint(_PUBLISHER_CHECK, name="chk_report_publications_publisher"),
        # Deferred: the receipt is written by the command machinery after the handler
        # that inserts this edition returns, inside the same transaction.
        sa.ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="report_publications_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "idx_report_publications_workspace",
        "report_publications",
        ["workspace_id", "published_at", "id"],
    )
    op.create_index(
        "idx_report_publications_board", "report_publications", ["board_id", "published_at"]
    )
    _immutable("report_publications")


def _create_items() -> None:
    op.create_table(
        "report_publication_items",
        sa.Column("publication_id", _UUID, primary_key=True),
        sa.Column("ordinal", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("artifact_id", _UUID, nullable=False),
        sa.Column("version_id", _UUID, nullable=False),
        sa.Column("materialization_id", _UUID, nullable=False),
        sa.Column("input_manifest_id", _UUID, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("definition_hash", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("presentation_hash", sa.String(64), nullable=False),
        sa.Column("input_vector_hash", sa.String(64), nullable=False),
        sa.Column("payload_bytes", sa.Integer, nullable=False),
        sa.Column("retained_point_count", sa.BigInteger, nullable=False),
        sa.Column("caption", sa.String(500), nullable=True),
        sa.Column("layout", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.UniqueConstraint("publication_id", "item_key", name="uq_report_items_key"),
        sa.UniqueConstraint(
            "publication_id",
            "item_key",
            "materialization_id",
            name="uq_report_items_key_evidence",
        ),
        sa.CheckConstraint(
            f"ordinal BETWEEN 0 AND {ITEM_LIMIT - 1} "
            "AND item_key ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
            f"AND kind IN {KINDS} "
            "AND (caption IS NULL OR length(caption) BETWEEN 1 AND 500)",
            name="chk_report_items_identity",
        ),
        sa.CheckConstraint(
            f"definition_hash {_DIGEST} AND payload_hash {_DIGEST} "
            f"AND presentation_hash {_DIGEST} AND input_vector_hash {_DIGEST} "
            "AND payload_bytes > 0 AND retained_point_count >= 0",
            name="chk_report_items_evidence",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(layout) = 'object' "
            f"AND octet_length(layout::text) <= {LAYOUT_BYTES}",
            name="chk_report_items_layout",
        ),
        sa.ForeignKeyConstraint(
            ["publication_id", "workspace_id"],
            ["report_publications.id", "report_publications.workspace_id"],
            name="report_items_publication_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="report_items_artifact_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["materialization_id", "version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="report_items_materialization_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="report_items_manifest_fkey",
            ondelete="RESTRICT",
        ),
    )
    _immutable("report_publication_items")


def _create_citations() -> None:
    op.create_table(
        "report_publication_citations",
        sa.Column("publication_id", _UUID, primary_key=True),
        sa.Column("narrative_item_key", sa.String(64), primary_key=True),
        sa.Column("ordinal", sa.SmallInteger, primary_key=True),
        sa.Column(
            "workspace_id",
            _UUID,
            sa.ForeignKey("workspaces.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("evidence_item_key", sa.String(64), nullable=False),
        sa.Column("cited_artifact_id", _UUID, nullable=False),
        sa.Column("cited_version_id", _UUID, nullable=False),
        sa.Column("cited_materialization_id", _UUID, nullable=False),
        sa.Column("cited_payload_hash", sa.String(64), nullable=False),
        sa.Column("label", sa.String(120), nullable=True),
        sa.CheckConstraint(
            f"ordinal BETWEEN 0 AND 255 AND cited_payload_hash {_DIGEST} "
            "AND narrative_item_key <> evidence_item_key",
            name="chk_report_citations_identity",
        ),
        sa.ForeignKeyConstraint(
            ["publication_id", "narrative_item_key"],
            ["report_publication_items.publication_id", "report_publication_items.item_key"],
            name="report_citations_narrative_fkey",
            ondelete="RESTRICT",
        ),
        # The cited materialization must be exactly what the cited item pinned in this
        # edition, not merely some evidence of the same artifact.
        sa.ForeignKeyConstraint(
            ["publication_id", "evidence_item_key", "cited_materialization_id"],
            [
                "report_publication_items.publication_id",
                "report_publication_items.item_key",
                "report_publication_items.materialization_id",
            ],
            name="report_citations_evidence_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["cited_materialization_id", "cited_version_id", "cited_artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="report_citations_pin_fkey",
            ondelete="RESTRICT",
        ),
    )
    _immutable("report_publication_citations")


def upgrade() -> None:
    """Create the publication tables and admit their audit target type."""
    _replace_audit_target_types(TARGET_TYPES)
    op.execute(_GUARD)
    _create_publications()
    _create_items()
    _create_citations()
    op.create_foreign_key(
        "report_export_requests_publication_fkey",
        "report_export_requests",
        "report_publications",
        ["publication_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="RESTRICT",
    )
    op.execute(_INSERT_GUARDS)
    for table in ("report_publication_items", "report_publication_citations"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_insert BEFORE INSERT ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.fermplot_guard_report_publication_insert()"
        )


def downgrade() -> None:
    """Remove an unused publication schema without destroying editions or audit history."""
    retained = op.get_bind().execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM public.report_publications) OR EXISTS "
            "(SELECT 1 FROM public.audit_logs WHERE target_type = 'report_publication')"
        )
    ).scalar_one()
    if retained:
        raise RuntimeError("Cannot downgrade retained report publication history")
    op.drop_constraint(
        "report_export_requests_publication_fkey",
        "report_export_requests",
        type_="foreignkey",
    )
    for table in (
        "report_publication_citations",
        "report_publication_items",
        "report_publications",
    ):
        op.execute(f"DROP TRIGGER trg_{table}_no_truncate ON {table}")
        op.execute(f"DROP TRIGGER trg_{table}_immutable ON {table}")
        op.drop_table(table)
    op.execute("DROP FUNCTION public.fermplot_guard_report_publication_insert()")
    op.execute("DROP FUNCTION public.fermplot_record_report_publication_transaction()")
    op.execute("DROP FUNCTION public.fermplot_guard_report_publication()")
    _replace_audit_target_types(PREVIOUS_TARGET_TYPES)
